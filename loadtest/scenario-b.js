// 情境 B：2,000 條即時連線同時訂閱同一個活動。用法見 loadtest/README.md。
//
// 只有連線而沒有座位變化時，量不到推送的成本，因此另有一批使用者持續下單、付款與取消。
// 每條連線都依前端的規則運作：先連線，再取得座位狀態，之後檢查每一則訊息的序號是否連續。
// 其中少數連線維持完整的座位狀態，結束時與後端逐一比對。

import { sleep } from 'k6';
import { SharedArray } from 'k6/data';
import exec from 'k6/execution';
import http from 'k6/http';
import { Counter, Trend } from 'k6/metrics';
import { WebSocket } from 'k6/websockets';

const BASE_URL = __ENV.BASE_URL || 'http://gateway/api/v1';
const INPUT_FILE = __ENV.INPUT_FILE || '/results/scenario-a-input.json';
const SUMMARY_FILE = __ENV.SUMMARY_FILE || '/results/scenario-b-summary.json';
const CONNECTIONS = Number(__ENV.CONNECTIONS || 2000);
const BUYERS = Number(__ENV.BUYERS === undefined ? 300 : __ENV.BUYERS);
const DURATION_SECONDS = Number(__ENV.DURATION_SECONDS || 60);
// 在這段時間內陸續連線。設為 0 時，所有人在同一瞬間連線並取得座位狀態
const CONNECT_SECONDS = Number(__ENV.CONNECT_SECONDS || 10);
// 停止下單後，等待付款與逾時釋放（鎖位 10 秒）結束，才能比對座位狀態
const SETTLE_SECONDS = Number(__ENV.SETTLE_SECONDS || 20);
const VERIFIED_CONNECTIONS = Math.min(20, CONNECTIONS);

function load(name, select) {
  return new SharedArray(name, () => select(JSON.parse(open(INPUT_FILE))));
}
const tokens = load('tokens', (input) => input.tokens);
const zones = load('zones', (input) => input.zones);
const eventId = load('event', (input) => [input.event_id])[0];

const pushLatency = new Trend('push_latency', true); // 座位變更到客戶端收到，單位為毫秒
const connectTime = new Trend('stream_connect_time', true);
const messageSize = new Trend('message_size');
const opened = new Counter('streams_opened');
const received = new Counter('seat_messages');
const receivedBytes = new Counter('seat_message_bytes');
const gaps = new Counter('sequence_gaps'); // 漏了事件，包含 heartbeat 的序號較新
const resyncs = new Counter('resyncs'); // 緩衝已滿而捨棄（R3）
const delayedHeartbeats = new Counter('delayed_heartbeats');
const closed = new Counter('streams_closed_early');
const verified = new Counter('verified_streams');
const mismatched = new Counter('mismatched_seats');
const finalSeq = new Trend('final_seq'); // 所有連線必須停在同一個序號

const REQUESTS = ['seat_status', 'create_order', 'start_payment', 'cancel_order'];

const buying = {
  executor: 'constant-vus',
  exec: 'buy',
  vus: BUYERS,
  startTime: `${CONNECT_SECONDS}s`,
  duration: `${DURATION_SECONDS}s`,
  gracefulStop: '15s',
};

export const options = {
  scenarios: {
    viewers: {
      executor: 'per-vu-iterations',
      exec: 'watch',
      vus: CONNECTIONS,
      iterations: 1,
      maxDuration: `${CONNECT_SECONDS + DURATION_SECONDS + SETTLE_SECONDS + 60}s`,
    },
    ...(BUYERS > 0 ? { buyers: buying } : {}),
  },
  summaryTrendStats: ['min', 'avg', 'med', 'p(95)', 'p(99)', 'max', 'count'],
  thresholds: Object.fromEntries(
    REQUESTS.map((name) => [`http_req_duration{name:${name}}`, ['max>=0']]),
  ),
};

http.setResponseCallback(http.expectedStatuses({ min: 200, max: 299 }, 409));

// ---- 觀看者 ----

// 只讀取開頭的欄位。每則訊息最多數十 KB，全部解析時 k6 會占滿 CPU，影響受測的服務
const SEATS = /^\{"type":"seats","from_seq":(\d+),"to_seq":(\d+),"oldest_change_at":"([^"]+)"/;

export function watch() {
  const index = exec.scenario.iterationInTest;
  const token = tokens[index % tokens.length];
  const seats = index < VERIFIED_CONNECTIONS ? new Map() : null;
  const endsAt = exec.scenario.startTime + 1000 * (CONNECT_SECONDS + DURATION_SECONDS + SETTLE_SECONDS);
  let seq = 0;
  let isEnding = false;

  // 取得期間收到的訊息會排在之後處理，等同先暫存再套用
  const synchronize = () => {
    const snapshot = getStatus(token);
    if (snapshot === null) return;
    seq = Number(/"seq":(\d+)/.exec(snapshot.slice(0, 100))[1]);
    if (seats) merge(seats, JSON.parse(snapshot).seats);
  };

  sleep(Math.random() * CONNECT_SECONDS);
  const startedAt = Date.now();
  const url = `${BASE_URL.replace('http', 'ws')}/events/${eventId}/seats/stream`;
  const socket = new WebSocket(url, null, { headers: { Cookie: `session=${token}` } });

  socket.onopen = () => {
    opened.add(1);
    connectTime.add(Date.now() - startedAt);
    synchronize();
    setTimeout(() => {
      isEnding = true;
      if (seats) verify(seats, token);
      finalSeq.add(seq);
      socket.close();
    }, Math.max(0, endsAt - Date.now()));
  };
  socket.onmessage = ({ data }) => {
    const match = SEATS.exec(data);
    if (match) {
      const [, from, to, changedAt] = match;
      pushLatency.add(Date.now() - Date.parse(changedAt));
      received.add(1);
      receivedBytes.add(data.length);
      messageSize.add(data.length);
      if (Number(to) <= seq) return;
      if (Number(from) > seq + 1) {
        gaps.add(1);
        synchronize();
        return;
      }
      seq = Number(to);
      if (seats) merge(seats, JSON.parse(data).changes);
      return;
    }
    const message = JSON.parse(data);
    if (message.type === 'resync') {
      resyncs.add(1);
      setTimeout(synchronize, Math.random() * 2000);
    } else if (message.type === 'heartbeat') {
      if (message.delayed) delayedHeartbeats.add(1);
      if (message.seq > seq) {
        gaps.add(1);
        synchronize();
      }
    }
  };
  // 連線失敗時也會觸發
  socket.onclose = () => {
    if (!isEnding) closed.add(1);
  };
}

function getStatus(token) {
  const response = request('seat_status', 'GET', `/events/${eventId}/seats/status`, token);
  return response.status === 200 ? response.body : null;
}

function merge(seats, changes) {
  for (const { seat_id, status, version } of changes) {
    const current = seats.get(seat_id);
    if (current === undefined || version > current.version) seats.set(seat_id, { status, version });
  }
}

function verify(seats, token) {
  const snapshot = getStatus(token);
  if (snapshot === null) return;
  const differences = JSON.parse(snapshot).seats.filter(({ seat_id, status, version }) => {
    const seat = seats.get(seat_id);
    return seat === undefined || seat.status !== status || seat.version !== version;
  });
  verified.add(1);
  mismatched.add(differences.length);
}

// ---- 購票者 ----

const orders = [];

export function buy() {
  // 使用觀看者之後的帳號，不足時共用
  const token = tokens[(CONNECTIONS + exec.scenario.iterationInTest) % tokens.length];
  const account = orders.token === undefined ? (orders.token = token) : orders.token;
  // 已接近每人 4 張的上限時，取消較早的訂單讓座位回流
  if (orders.length >= 2) {
    request('cancel_order', 'POST', `/orders/${orders.shift()}/cancel`, account);
  } else {
    const body = JSON.stringify({
      event_id: eventId,
      zone_code: zones[Math.floor(Math.random() * zones.length)],
      quantity: 1 + Math.floor(Math.random() * 2),
    });
    const headers = { 'Idempotency-Key': crypto.randomUUID() };
    const response = request('create_order', 'POST', '/orders', account, body, headers);
    if (response.status === 201) {
      const { id } = response.json();
      orders.push(id);
      if (Math.random() < 0.5) request('start_payment', 'POST', `/orders/${id}/payments`, account);
    }
  }
  sleep(0.5 + Math.random());
}

function request(name, method, path, token, body = null, headers = {}) {
  return http.request(method, `${BASE_URL}${path}`, body, {
    headers: { 'Content-Type': 'application/json', 'Accept-Encoding': 'gzip', ...headers },
    cookies: { session: token },
    tags: { name },
  });
}

// ---- 結果 ----

export function handleSummary(data) {
  const metric = (name) => (data.metrics[name] ? data.metrics[name].values : {});
  const count = (name) => metric(name).count || 0;
  const stats = (name) => {
    const values = metric(name);
    if (!values.count) return '沒有資料';
    const parts = ['med', 'p(95)', 'p(99)', 'max'].map((stat) => values[stat].toFixed(0));
    return `${parts.join(' / ')}（${values.count} 次）`;
  };
  const seconds = DURATION_SECONDS + SETTLE_SECONDS;
  const seqs = metric('final_seq');
  const lines = [
    '',
    `連線：預定 ${CONNECTIONS}，成功 ${count('streams_opened')}，提前中斷 ${count('streams_closed_early')}`,
    `購票者 ${BUYERS}，下單期間 ${DURATION_SECONDS} 秒，之後等待 ${SETTLE_SECONDS} 秒`,
    '',
    'p50 / p95 / p99 / 最大，單位為毫秒',
    `  推送的延遲（座位變更到收到）：${stats('push_latency')}`,
    `  建立連線：${stats('stream_connect_time')}`,
    ...REQUESTS.map((name) => `  ${name}：${stats(`http_req_duration{name:${name}}`)}`),
    `  全部：${stats('http_req_duration')}`,
    // 包含連線與等待的時間，且不含即時連線的訊息
    `RPS：${(count('http_reqs') / (data.state.testRunDurationMs / 1000)).toFixed(0)}`,
    '',
    `座位訊息：每條連線 ${(count('seat_messages') / Math.max(1, count('streams_opened'))).toFixed(0)} 則，` +
      `大小 p50 ${(metric('message_size').med || 0).toFixed(0)}、最大 ${metric('message_size').max || 0} bytes，` +
      `全部連線平均每秒 ${(count('seat_message_bytes') / seconds / 1e6).toFixed(1)} MB`,
    `漏事件：${count('sequence_gaps')}，緩衝已滿：${count('resyncs')}，標示延遲的 heartbeat：${count('delayed_heartbeats')}`,
    `結束時的序號：最小 ${seqs.min}，最大 ${seqs.max}（${seqs.count || 0} 條連線）`,
    `與後端比對：${count('verified_streams')} 條連線，不同的座位 ${count('mismatched_seats')} 個`,
    `HTTP 錯誤率（不含 409）：${((metric('http_req_failed').rate || 0) * 100).toFixed(3)}%`,
    '',
  ];
  return { stdout: lines.join('\n'), [SUMMARY_FILE]: JSON.stringify(data, null, 2) };
}

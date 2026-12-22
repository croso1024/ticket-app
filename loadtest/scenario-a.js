// 情境 A：單一活動 10,000 個座位，3,000 個虛擬使用者持續搶購 60 秒。用法見 loadtest/README.md。
//
// 每個虛擬使用者使用自己的帳號，反覆執行：下單 → 付款、取消或放棄 → 再次下單，直到時間結束。
// 已買滿 4 張的人會查看訂單，或取消一筆已付款的訂單後重新搶購，讓座位持續回流（DESIGN.md T1）。

import { sleep } from 'k6';
import { SharedArray } from 'k6/data';
import exec from 'k6/execution';
import http from 'k6/http';
import { Counter, Trend } from 'k6/metrics';

const BASE_URL = __ENV.BASE_URL || 'http://gateway/api/v1';
const INPUT_FILE = __ENV.INPUT_FILE || '/results/scenario-a-input.json';
const SUMMARY_FILE = __ENV.SUMMARY_FILE || '/results/scenario-a-summary.json';
const VUS = Number(__ENV.VUS || 3000);
const DURATION_SECONDS = Number(__ENV.DURATION_SECONDS || 60);

function ratio(name, fallback) {
  return __ENV[name] === undefined ? fallback : Number(__ENV[name]);
}

// 使用者的行為。題目沒有規定，記錄於 DESIGN.md T6
const THINK_SECONDS = [1, 3];
const SPECIFIED_SEATS_RATIO = 0.2;
const CANCEL_RATIO = ratio('CANCEL_RATIO', 0.15);
const ABANDON_RATIO = ratio('ABANDON_RATIO', 0.15); // 其餘的人付款
const REFUND_RATIO = ratio('REFUND_RATIO', 0.3); // 已買滿的人取消一筆已付款的訂單，其餘查看訂單
const MAX_SEATS = 4;
const MAX_RETRIES = 3;
const POLL_SECONDS = 1; // docs/API.md「前端的查詢頻率」

// 只解析一次，由所有虛擬使用者共用
function load(name, select) {
  return new SharedArray(name, () => select(JSON.parse(open(INPUT_FILE))));
}
const tokens = load('tokens', (input) => input.tokens);
const seatIds = load('seat_ids', (input) => input.seat_ids);
const zones = load('zones', (input) => input.zones);
const eventId = load('event', (input) => [input.event_id])[0];

const REQUESTS = ['create_order', 'start_payment', 'get_order', 'cancel_order', 'list_orders'];
const ORDER_RESULTS = [
  'created',
  'seats_unavailable',
  'purchase_limit_exceeded',
  'idempotency_in_progress',
  'failed',
];
const ORDER_ENDINGS = ['paid', 'cancelled', 'abandoned', 'expired', 'refunded'];
const FAILURES = ['no_response', '500', '502', '503', '504', 'other'];

const orderResults = new Counter('order_results'); // 每次下單的結果，重試以最後一次為準
const orderEndings = new Counter('order_endings');
const failures = new Counter('failures');
const replays = new Counter('idempotency_replays');
const holdSeconds = new Trend('hold_seconds'); // 由回應取得，確認 API 實際使用的鎖位時間

// k6 只在有門檻時才將依標籤細分的指標放入摘要，因此加上必定成立的門檻
function breakdown(metric, tag, values, threshold) {
  return Object.fromEntries(values.map((value) => [`${metric}{${tag}:${value}}`, [threshold]]));
}

export const options = {
  scenarios: {
    rush: {
      executor: 'constant-vus',
      vus: VUS,
      duration: `${DURATION_SECONDS}s`,
      // 時間到之後不再送出新的請求，只等待進行中的請求
      gracefulStop: '65s',
    },
  },
  summaryTrendStats: ['avg', 'med', 'p(95)', 'p(99)', 'max', 'count'],
  thresholds: {
    ...breakdown('http_req_duration', 'name', REQUESTS, 'max>=0'),
    ...breakdown('order_results', 'result', ORDER_RESULTS, 'count>=0'),
    ...breakdown('order_endings', 'ending', ORDER_ENDINGS, 'count>=0'),
    ...breakdown('failures', 'kind', FAILURES, 'count>=0'),
  },
};

// 409 是搶票時的正常結果，不算錯誤（M2）。其他 4xx 代表腳本有錯，也必須視為失敗才會被發現
http.setResponseCallback(http.expectedStatuses({ min: 200, max: 299 }, 409));

// 此使用者已付款的訂單。k6 的每個虛擬使用者各有一份，並在多次執行之間保留
const owned = [];

export default function () {
  // k6 停止之前的短暫時間內不再送出請求，也不空轉
  if (isOver()) {
    sleep(1);
    return;
  }
  const remaining = MAX_SEATS - owned.reduce((sum, order) => sum + order.items.length, 0);
  if (remaining > 0) {
    buy(remaining);
  } else if (Math.random() < REFUND_RATIO) {
    refund();
  } else {
    request('list_orders', 'GET', `/orders?event_id=${eventId}`);
  }
  think();
}

function buy(remaining) {
  const order = createOrder(1 + randomInt(Math.min(remaining, MAX_SEATS)));
  if (order === null) return;
  holdSeconds.add((Date.parse(order.hold_expires_at) - Date.parse(order.created_at)) / 1000);
  // 以伺服器的時間計算剩餘時間，不受時鐘差異影響
  const heldUntil =
    Date.now() + Date.parse(order.hold_expires_at) - Date.parse(order.server_time);
  think();
  if (isOver()) return;
  const choice = Math.random();
  if (choice < CANCEL_RATIO) {
    const cancelled = request('cancel_order', 'POST', `/orders/${order.id}/cancel`);
    end(cancelled.status === 200 ? 'cancelled' : 'expired');
  } else if (choice < CANCEL_RATIO + ABANDON_RATIO) {
    pause((heldUntil - Date.now()) / 1000);
    if (!isOver()) end('abandoned');
  } else {
    pay(order, heldUntil);
  }
}

function createOrder(quantity) {
  const selection =
    Math.random() < SPECIFIED_SEATS_RATIO
      ? { seat_ids: adjacentSeats(quantity) }
      : { zone_code: zones[randomInt(zones.length)], quantity };
  const body = JSON.stringify({ event_id: eventId, ...selection });
  const key = crypto.randomUUID();
  for (let attempt = 0; attempt <= MAX_RETRIES && !isOver(); attempt++) {
    const response = request('create_order', 'POST', '/orders', body, { 'Idempotency-Key': key });
    if (response.headers['Idempotency-Replayed']) replays.add(1);
    if (response.status === 201) {
      orderResults.add(1, { result: 'created' });
      return response.json();
    }
    const code = errorCode(response);
    // 沒有得到結果時，以相同的 key 重送，不會重複下單
    if (!isTransient(response) && code !== 'idempotency_in_progress') {
      orderResults.add(1, { result: ORDER_RESULTS.includes(code) ? code : 'failed' });
      return null;
    }
    think();
  }
  // 重試途中時間結束的不計入
  if (!isOver()) orderResults.add(1, { result: 'failed' });
  return null;
}

// 付款失敗時在期限內再次付款（B5）
function pay(order, heldUntil) {
  while (!isOver() && Date.now() < heldUntil) {
    const response = request('start_payment', 'POST', `/orders/${order.id}/payments`);
    if (response.status === 409 && errorCode(response) === 'order_expired') break;
    const status = waitForPayment(order);
    if (status === 'paid') {
      owned.push(order);
      end('paid');
      return;
    }
    if (status === 'expired') break;
    think();
  }
  // 時間已到而沒有結果的訂單不計入
  if (!isOver()) end('expired');
}

function waitForPayment(order) {
  while (true) {
    pause(POLL_SECONDS);
    if (isOver()) return null;
    const response = request('get_order', 'GET', `/orders/${order.id}`);
    if (response.status !== 200) continue;
    const status = response.json('status');
    if (status !== 'payment_processing') return status;
  }
}

function refund() {
  const order = owned[randomInt(owned.length)];
  const response = request('cancel_order', 'POST', `/orders/${order.id}/cancel`);
  if (response.status !== 200) return;
  owned.splice(owned.indexOf(order), 1);
  end('refunded');
}

function request(name, method, path, body = null, headers = {}) {
  const response = http.request(method, `${BASE_URL}${path}`, body, {
    headers: { 'Content-Type': 'application/json', ...headers },
    cookies: { session: tokens[exec.vu.idInTest - 1] },
    // 以名稱彙總，否則每個訂單編號都會成為不同的網址
    tags: { name },
  });
  if (response.status === 0) {
    failures.add(1, { kind: 'no_response' });
  } else if (response.status >= 400 && response.status !== 409) {
    const kind = String(response.status);
    failures.add(1, { kind: FAILURES.includes(kind) ? kind : 'other' });
  }
  return response;
}

function isTransient(response) {
  return response.status === 0 || response.status >= 500;
}

function errorCode(response) {
  if (response.status === 0) return null;
  try {
    return response.json('error.code');
  } catch (_) {
    return null;
  }
}

function end(ending) {
  orderEndings.add(1, { ending });
}

// 編號連續，因此通常為相鄰的座位
function adjacentSeats(quantity) {
  const first = randomInt(seatIds.length - quantity + 1);
  return Array.from({ length: quantity }, (_, offset) => seatIds[first + offset]);
}

function randomInt(limit) {
  return Math.floor(Math.random() * limit);
}

function think() {
  const [min, max] = THINK_SECONDS;
  pause(min + Math.random() * (max - min));
}

function remainingSeconds() {
  return (exec.scenario.startTime + DURATION_SECONDS * 1000 - Date.now()) / 1000;
}

function isOver() {
  return remainingSeconds() <= 0;
}

function pause(seconds) {
  sleep(Math.max(0, Math.min(seconds, remainingSeconds())));
}

export function handleSummary(data) {
  const metric = (name) => (data.metrics[name] ? data.metrics[name].values : {});
  const count = (name) => metric(name).count || 0;
  const counts = (name, tag, values) =>
    values.map((value) => `  ${value}：${count(`${name}{${tag}:${value}}`)}`);
  const latency = (name) => {
    const values = metric(name);
    if (!values.count) return '沒有請求';
    const stats = ['med', 'p(95)', 'p(99)', 'max'].map((stat) => values[stat].toFixed(0));
    return `${stats.join(' / ')}（${values.count} 次）`;
  };
  const sold = count('order_results{result:created}');
  const unavailable = count('order_results{result:seats_unavailable}');
  const seconds = data.state.testRunDurationMs / 1000;
  const lines = [
    '',
    `虛擬使用者 ${VUS}，實際執行 ${seconds.toFixed(1)} 秒，鎖位時間最長 ${metric('hold_seconds').max} 秒`,
    `RPS：${(count('http_reqs') / seconds).toFixed(0)}`,
    `錯誤率（不含 409）：${(metric('http_req_failed').rate * 100).toFixed(3)}%`,
    `購票失敗率（M7）：${((unavailable / Math.max(1, sold + unavailable)) * 100).toFixed(1)}%`,
    '',
    '延遲 p50 / p95 / p99 / 最大，單位為毫秒',
    `  全部：${latency('http_req_duration')}`,
    ...REQUESTS.map((name) => `  ${name}：${latency(`http_req_duration{name:${name}}`)}`),
    `  建立連線前的等待：${latency('http_req_blocked')}`,
    '',
    '下單的結果',
    ...counts('order_results', 'result', ORDER_RESULTS),
    `  重送後取得先前的結果：${count('idempotency_replays')}`,
    '訂單的結局',
    ...counts('order_endings', 'ending', ORDER_ENDINGS),
    '失敗的請求',
    ...counts('failures', 'kind', FAILURES),
    '',
  ];
  return { stdout: lines.join('\n'), [SUMMARY_FILE]: JSON.stringify(data, null, 2) };
}

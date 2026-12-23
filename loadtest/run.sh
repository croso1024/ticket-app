#!/usr/bin/env bash
# 依序執行壓測，每一輪都重新準備資料、檢查一致性並保存結果。用法見 loadtest/README.md「一次執行全部」。
#
# 必須能以 macOS 內建的 bash 3.2 執行；變數後方緊接中文時一律寫成 ${name}，否則 3.2 可能誤判變數名稱。
set -euo pipefail
cd "$(dirname "$0")/.."
# docker compose 會讀走標準輸入，之後就讀不到使用者對確認的回答，因此另外保留
exec 3<&0 </dev/null

export COMPOSE_PROGRESS=quiet
RUN_ID=$(date +%Y%m%d-%H%M%S)
SAMPLER=""
STEP=0

usage() {
  cat <<'TEXT'
用法：loadtest/run.sh check|smoke|all|步驟...

  check   只檢查環境，不啟動服務
  smoke   以很小的規模走完所有步驟，約 4 分鐘。用來確認環境，數據沒有意義
  all     正式壓測：a a a b b ab a2

步驟，可自行組合，例如 `loadtest/run.sh a a b`：
  a       情境 A，4 個 API 副本
  b       情境 B，4 個 API 副本
  ab      兩個情境同時執行，4 個 API 副本
  a2      情境 A，2 個 API 副本，用於瓶頸分析的對照
TEXT
}

compose() { docker compose -f compose.loadtest.yaml "$@"; }
say() { printf '\n[%s] %s\n' "$(date +%T)" "$*"; }
fail() { printf '\n錯誤：%s\n' "$*" >&2; exit 1; }

# 容器內的變數，不可由主機展開
# shellcheck disable=SC2016
psql() { compose exec -T postgres sh -c 'exec psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" "$@"' psql "$@"; }

stop_sampler() {
  if [ -n "$SAMPLER" ]; then
    kill "$SAMPLER" 2>/dev/null || true
    wait "$SAMPLER" 2>/dev/null || true
    SAMPLER=""
  fi
}
trap stop_sampler EXIT

# ---- 開始前的檢查 ----

WARNINGS=0
warn() { WARNINGS=$((WARNINGS + 1)); printf '  注意：%s\n' "$*"; }

check_environment() {
  say "檢查環境"
  docker info >/dev/null 2>&1 || fail "無法連線到 Docker，請先啟動 Docker Desktop 或 OrbStack"
  local cpus others changed
  cpus=$(docker info --format '{{.NCPU}}')
  printf '  Docker 可使用 %s 個 CPU、%s bytes 記憶體，commit %s\n' \
    "$cpus" "$(docker info --format '{{.MemTotal}}')" "$(git rev-parse --short HEAD)"
  [ "$cpus" -ge 8 ] || warn "少於 8 個 CPU。資料庫、API 與 k6 共用同一台主機，數據不能代表系統的能力"
  [ -z "$(git status --porcelain --untracked-files=no)" ] || warn "有尚未 commit 的修改，無法由 commit 重現結果"
  others=$(docker ps --format '{{.Names}}' | grep -cv '^ticket-app-loadtest-' || true)
  [ "$others" -eq 0 ] || warn "有 ${others} 個其他專案的容器正在執行，會占用 CPU"
  # .env 也會套用到壓測的環境。只列出會影響數據的名稱，不顯示內容
  changed=$(diff <(compose --env-file /dev/null config) <(compose config) |
    sed -n 's/^> *\([A-Z][A-Z_]*\):.*/\1/p' | sort -u | grep -vE '^(ALLOWED_ORIGINS|DB_POOL_SIZE|DATABASE_URL|POSTGRES_.*|.*_PASSWORD|.*_SECRET)$' | tr '\n' ' ' || true)
  [ -z "$changed" ] || warn ".env 改變了壓測的設定：${changed}"
  if command -v pmset >/dev/null; then
    case "$(pmset -g batt)" in *'Battery Power'*) warn "正在使用電池，CPU 可能降速" ;; esac
  fi
}

check_existing_data() {
  local events
  events=$(psql -Atc 'SELECT count(*) FROM events')
  [ "$events" -eq 0 ] || warn "資料庫內有 ${events} 場先前壓測的活動。清除方式見 loadtest/README.md「一次執行全部」"
}

confirm_warnings() {
  [ "$WARNINGS" -gt 0 ] || return 0
  local answer=""
  printf '\n有 %s 項需要注意，仍要執行正式壓測嗎？[y/N] ' "$WARNINGS"
  read -r answer <&3 || true
  [ "$answer" = y ] || fail "已取消"
}

record_environment() {
  {
    printf 'commit：%s\n' "$(git rev-parse HEAD)"
    printf '開始時間：%s\n' "$(date '+%Y-%m-%d %H:%M:%S %z')"
    printf '作業系統：%s\n' "$(uname -srm)"
    if [ "$(uname)" = Darwin ]; then
      printf 'CPU：%s，%s 核心\n' "$(sysctl -n machdep.cpu.brand_string)" "$(sysctl -n hw.ncpu)"
      printf '記憶體：%s GB\n' "$(($(sysctl -n hw.memsize) / 1073741824))"
      printf 'macOS：%s\n' "$(sw_vers -productVersion)"
    else
      printf 'CPU：%s，%s 核心\n' "$(sed -n 's/^model name.*: //p' /proc/cpuinfo | head -1)" "$(nproc)"
      printf '記憶體：%s GB\n' "$(($(sed -n 's/^MemTotal: *\([0-9]*\).*/\1/p' /proc/meminfo) / 1048576))"
    fi
    docker info --format 'Docker：{{.ServerVersion}}（{{.OperatingSystem}}），{{.NCPU}} CPU，{{.MemTotal}} bytes'
    printf 'Compose：%s\n' "$(docker compose version --short)"
    printf 'k6：%s\n' "$(compose run --rm -T k6 version | head -1)"
    printf 'PostgreSQL：%s\n' "$(psql -Atc 'SHOW server_version')"
  } > "$OUT/environment.txt"
}

# ---- 執行途中的取樣 ----

# 每輪約 2～3 秒：每個容器的 CPU 與記憶體，以及 API 的資料庫連線正在做什麼
sample() {
  local delay=$1 seconds=$2 name=$3 end
  # 少一次取樣不影響結果，不可因此停止後續的取樣
  set +e
  sleep "$delay"
  end=$(($(date +%s) + seconds))
  while [ "$(date +%s)" -lt "$end" ]; do
    docker stats --no-stream --format '{{.Name}},{{.CPUPerc}},{{.MemUsage}}' | sed "s/^/$(date +%s),/"
    psql -AtF, -c "SELECT extract(epoch FROM now())::bigint, 'db',
        count(*) FILTER (WHERE state = 'active' AND wait_event_type IS DISTINCT FROM 'Lock'),
        count(*) FILTER (WHERE state = 'active' AND wait_event_type = 'Lock'),
        count(*) FILTER (WHERE state LIKE 'idle in transaction%'), count(*)
      FROM pg_stat_activity WHERE application_name = 'api'"
  done > "$OUT/$name.samples.csv" 2>/dev/null
}

summarize_samples() {
  awk -F, '
    $2 == "db" { running += $3; locked += $4; idle += $5; total += $6; checks++; next }
    {
      name = $2
      if (sub(/^ticket-app-loadtest-/, "", name)) sub(/^k6-run-.*/, "k6", name)
      else { other[$1] += $3; next }
      cpu = $3 + 0; split($4, memory, " "); used = memory[1] + 0
      if (memory[1] ~ /GiB/) used *= 1024
      sum[name] += cpu; count[name]++
      if (cpu > peak[name]) peak[name] = cpu
      if (used > high[name]) high[name] = used
    }
    END {
      for (name in sum)
        printf "%-20s CPU 平均 %4.0f%%、最高 %4.0f%%，記憶體最高 %5.0f MiB（%d 次）\n", name, sum[name] / count[name], peak[name], high[name], count[name] | "sort"
      close("sort")
      for (at in other) { others += other[at]; samples++ }
      if (samples) printf "其他專案的容器合計 CPU 平均 %.0f%%\n", others / samples
      if (checks) printf "API 的資料庫連線平均：執行中 %.1f，等待鎖 %.1f，transaction 中等待 API %.1f，全部 %.0f\n", running / checks, locked / checks, idle / checks, total / checks
    }' "$OUT/$1.samples.csv"
}

# ---- 各步驟 ----

use_replicas() {
  # 必須 export。每個 `docker compose run` 都會重新套用設定，只在 `up` 設定時，下一個指令就會將
  # 副本數與連線數改回預設值
  export API_REPLICAS=$1 DB_POOL_SIZE=$2
  compose up -d --wait
}

run_k6() {
  local script=$1 name=$2
  shift 2
  compose run --rm -T -e SUMMARY_FILE="/results/$name.json" "$@" \
    k6 run --quiet "/scripts/$script.js" > "$OUT/$name.txt" 2>&1 || { cat "$OUT/$name.txt"; fail "k6 執行失敗"; }
  cp "loadtest/results/$name.json" "$OUT/$name.json"
  cat "$OUT/$name.txt"
}

# k6 摘要中以 `名稱：` 開頭的那一行
value_of() { sed -n "s/^ *$2：//p" "$OUT/$1.txt"; }

add_overview() {
  local name=$1 late=$2 alerts=$3
  printf '| %s | %s | %s | %s | %s | %s | %s | 通過 |\n' "$name" "$API_REPLICAS" \
    "$(value_of "$name" RPS)" "$(value_of "$name" 全部)" \
    "$(value_of "$name" '.*錯誤率（不含 409）')" "$late" "$alerts" >> "$OUT/overview.md"
}

run_step() {
  local kind=$1 replicas=4 pool=10 name event since late alerts names="" id
  if [ "$kind" = a2 ]; then replicas=2 pool=20; fi
  STEP=$((STEP + 1))
  name=$(printf '%02d-%s' "$STEP" "$kind")
  say "第 ${STEP} 輪：${kind}，${replicas} 個 API 副本"
  use_replicas "$replicas" "$pool"
  event=$(compose run --rm -T prepare | sed -n 's/.*"event_id": \([0-9]*\).*/\1/p')
  [ -n "$event" ] || fail "無法準備壓測的資料"
  since=$(psql -Atc 'SELECT now()')

  case "$kind" in
    a | a2)
      sample "$RAMP" "$((A_SECONDS - RAMP))" "$name" & SAMPLER=$!
      run_k6 scenario-a "$name" -e VUS="$VUS" -e DURATION_SECONDS="$A_SECONDS"
      names=$name
      ;;
    b)
      sample "$((CONNECT + RAMP))" "$((B_SECONDS - RAMP))" "$name" & SAMPLER=$!
      run_k6 scenario-b "$name" -e CONNECTIONS="$CONNECTIONS" -e BUYERS="$BUYERS" \
        -e CONNECT_SECONDS="$CONNECT" -e DURATION_SECONDS="$B_SECONDS"
      names=$name
      ;;
    ab)
      # 情境 B 必須在情境 A 的座位都不再改變後才比對，否則會誤報座位不同，因此多執行 30 秒
      run_k6 scenario-b "$name-b" -e CONNECTIONS="$CONNECTIONS" -e BUYERS=0 \
        -e CONNECT_SECONDS="$CONNECT" -e DURATION_SECONDS="$((A_SECONDS + 30))" > /dev/null &
      local streams=$!
      sleep "$((CONNECT + 3))"
      sample "$RAMP" "$((A_SECONDS - RAMP))" "$name" & SAMPLER=$!
      run_k6 scenario-a "$name-a" -e VUS="$VUS" -e DURATION_SECONDS="$A_SECONDS"
      wait "$streams" || fail "情境 B 執行失敗，見 ${OUT}/${name}-b.txt"
      cat "$OUT/$name-b.txt"
      names="$name-a $name-b"
      ;;
    *) fail "沒有這個步驟：${kind}" ;;
  esac
  wait "$SAMPLER" || true
  SAMPLER=""

  say "檢查一致性，並取得資料庫的數據"
  compose exec -T api python -m app.tools.consistency --wait 60 > "$OUT/$name.consistency.json" ||
    { cat "$OUT/$name.consistency.json"; fail "一致性檢查不通過，保留現場，不再執行後續步驟"; }
  # 沒有任何訂單時檢查也會通過
  grep -q '"orders": {' "$OUT/$name.consistency.json" || fail "沒有任何訂單，一致性檢查沒有意義"
  [ "$(compose ps -q api | wc -l)" -eq "$replicas" ] || fail "API 的副本數不是 ${replicas}"
  psql -q -v event_id="$event" -v since="$since" < loadtest/metrics.sql > "$OUT/$name.database.txt"
  {
    summarize_samples "$name"
    for id in $(compose ps -q); do
      docker inspect --format '{{.Name}} 重啟 {{.RestartCount}} 次，OOM {{.State.OOMKilled}}' "$id"
    done
  } > "$OUT/$name.resources.txt"
  cat "$OUT/$name.database.txt" "$OUT/$name.resources.txt"
  late=$(psql -Atc "SELECT coalesce(round(100.0 * count(*) FILTER (WHERE orders.status = 'expired')
      / nullif(count(*), 0), 2)::text || '%', '-')
    FROM payments JOIN orders ON orders.id = order_id
    WHERE event_id = $event AND succeeded_at IS NOT NULL")
  alerts=$(psql -Atc "SELECT count(*) FROM alerts WHERE last_triggered_at >= '$since'")
  for id in $names; do add_overview "$id" "$late" "$alerts"; done
}

# ---- 主程式 ----

[ $# -gt 0 ] || { usage; exit 1; }
VUS=3000 A_SECONDS=60 CONNECTIONS=2000 BUYERS=300 CONNECT=10 B_SECONDS=60 RAMP=10
OUT="loadtest/reports/$RUN_ID"
case "$1" in
  check) check_environment; exit 0 ;;
  smoke)
    set -- a b ab a2
    VUS=150 A_SECONDS=15 CONNECTIONS=100 BUYERS=30 CONNECT=2 B_SECONDS=10 RAMP=5
    # 不提交至 repo
    OUT="loadtest/results/smoke-$RUN_ID"
    ;;
  all) set -- a a a b b ab a2 ;;
  -h | --help) usage; exit 0 ;;
esac
for kind in "$@"; do
  case "$kind" in a | b | ab | a2) ;; *) usage; exit 1 ;; esac
done

check_environment
say "建置並啟動服務"
compose --profile tools build
use_replicas 4 10
check_existing_data
case "$OUT" in */smoke-*) ;; *) confirm_warnings ;; esac
# macOS 執行期間不進入睡眠
if command -v caffeinate >/dev/null; then caffeinate -dims -w $$ & fi

mkdir -p "$OUT" loadtest/results
record_environment
{
  printf '| 步驟 | API 副本 | RPS | p50 / p95 / p99 / 最大（ms） | 錯誤率 | 付款太晚 | 告警 | 一致性 |\n'
  printf '|---|---|---|---|---|---|---|---|\n'
} > "$OUT/overview.md"
for kind in "$@"; do run_step "$kind"; done
use_replicas 4 10

say "全部完成，結果位於 ${OUT}"
cat "$OUT/overview.md"

#!/usr/bin/env bash
# Laptop side of the Railway deploy: voice worker (Zipformer CPU + VieNeu GPU) on
# 127.0.0.1 and a Cloudflare Quick Tunnel in front of it. Stops both on Ctrl+C.
#
#   VOICE_PYTHON=/path/to/worker/venv/bin/python deploy/laptop/voice-tunnel.sh [options]
#
# Options
#   --no-tunnel        start and warm the worker only (local check)
#   --reuse-worker     a worker already listens on VOICE_PORT; only open the tunnel
#                      (its token must equal the one used here)
#   --update-railway   after the tunnel is up, set FINTWIN_VOICE_WORKER_URL on the
#                      Railway API service with the Railway CLI (triggers a redeploy)
#
# Environment
#   VOICE_PYTHON               python of the worker venv (default services/voice_call/.venv/bin/python)
#   VOICE_PORT                 worker port (default 8021)
#   FINTWIN_DEPLOY_STATE       state dir for token, logs, URL (default ~/.fintwin)
#   FINTWIN_VOICE_WORKER_TOKEN overrides the token file (default: STATE/worker-token, created if missing)
#   FINTWIN_VOICE_MODELS_DIR   default services/voice_call/models
#   FINTWIN_VOICE_TTS_ENGINE   auto | turbo-gpu | turbo-int8 | turbo-fp32 (default auto)
#   RAILWAY_API_SERVICE        Railway service name of the API (default api)
#
# The token and audio are never printed or logged by this script.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
PORT=${VOICE_PORT:-8021}
STATE=${FINTWIN_DEPLOY_STATE:-$HOME/.fintwin}
PY=${VOICE_PYTHON:-$ROOT/services/voice_call/.venv/bin/python}
MODELS=${FINTWIN_VOICE_MODELS_DIR:-$ROOT/services/voice_call/models}
ENGINE=${FINTWIN_VOICE_TTS_ENGINE:-auto}
API_SERVICE=${RAILWAY_API_SERVICE:-api}
LOCAL=http://127.0.0.1:$PORT
TUNNEL=1 REUSE=0 UPDATE=0
for arg in "$@"; do
  case $arg in
    --no-tunnel) TUNNEL=0 ;;
    --reuse-worker) REUSE=1 ;;
    --update-railway) UPDATE=1 ;;
    -h|--help) sed -n '2,25p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

say() { printf '\033[1m[voice-tunnel]\033[0m %s\n' "$*"; }
die() { printf '\033[31m[voice-tunnel] %s\033[0m\n' "$*" >&2; exit 1; }

mkdir -p "$STATE" && chmod 700 "$STATE"
if [[ -z ${FINTWIN_VOICE_WORKER_TOKEN:-} ]]; then
  if [[ ! -s $STATE/worker-token ]]; then
    (umask 077; openssl rand -hex 32 > "$STATE/worker-token")
    say "created a new worker token in $STATE/worker-token (paste it into Railway once)"
  fi
  FINTWIN_VOICE_WORKER_TOKEN=$(<"$STATE/worker-token")
fi
export FINTWIN_VOICE_WORKER_TOKEN
AUTH_HEADER="Authorization: Bearer $FINTWIN_VOICE_WORKER_TOKEN"

CURL_DNS=()  # set to DNS-over-HTTPS once the tunnel exists (see below)
PIDS=()     # everything to stop on exit
WATCH=()    # worker/tunnel: if one dies, stop the rest
cleanup() {
  trap - EXIT
  for pid in "${PIDS[@]}"; do kill "$pid" 2>/dev/null || true; done
  wait 2>/dev/null || true
  say "stopped"
}
trap cleanup EXIT
trap 'exit 130' INT TERM   # Ctrl+C -> exit -> cleanup runs once

# Keep the laptop awake for as long as this script runs.
if command -v systemd-inhibit >/dev/null; then
  systemd-inhibit --what=sleep:idle:handle-lid-switch --who=fintwin --why="FinTwin voice demo" \
    sleep infinity &
  PIDS+=($!)
fi

port_open() { (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; }
speak() {  # speak URL LABEL: one TTS request; prints status, first byte, total; fails unless 200
  local out
  out=$(curl -s "${CURL_DNS[@]}" -o /dev/null --max-time 60 -w "%{http_code} %{time_starttransfer} %{time_total}" \
    -X POST "$1/internal/voice/speech" -H "$AUTH_HEADER" -H 'Content-Type: application/json' \
    --data '{"text":"Tháng này bạn còn có thể chi mười hai triệu đồng trước kỳ lương. Mình chưa tạo bản nháp nào."}' || true)
  read -r code first total <<<"$out"
  say "$2: HTTP $code  first byte ${first}s  total ${total}s"
  [[ $code == 200 ]] || die "$2 failed (HTTP $code). 401 means the token differs from the worker's."
}

if [[ $REUSE == 1 ]]; then
  port_open || die "--reuse-worker: nothing listens on $LOCAL"
  say "reusing the worker on $LOCAL"
else
  port_open && die "port $PORT is busy. Stop that process or use --reuse-worker."
  [[ -x $PY ]] || die "worker python not found: $PY (set VOICE_PYTHON)"
  [[ -d $MODELS ]] || die "models not found: $MODELS (run services/voice_call/scripts/download_models.sh)"
  say "starting the worker ($ENGINE) on $LOCAL; log: $STATE/worker.log"
  ( cd "$ROOT/services/voice_call" && FINTWIN_VOICE_MODELS_DIR=$MODELS FINTWIN_VOICE_TTS_ENGINE=$ENGINE \
      PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
      exec "$PY" -m uvicorn voice_call.worker:app --host 127.0.0.1 --port "$PORT" --no-access-log ) \
      > "$STATE/worker.log" 2>&1 &
  PIDS+=($!); WATCH+=($!)
  for _ in $(seq 120); do port_open && break; kill -0 "${PIDS[-1]}" 2>/dev/null || die "worker exited; see $STATE/worker.log"; sleep 1; done
  port_open || die "worker did not open $LOCAL within 120 s"
fi

code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$LOCAL/internal/voice/speech")
[[ $code == 401 ]] || die "expected 401 without a token from $LOCAL, got $code"
say "warming up the TTS model (first call can take 10–15 s)"
speak "$LOCAL" "warm-up 1"
speak "$LOCAL" "warm-up 2"
# The STT model loads on its first request (~3 s, measured) and the worker answers other
# transcriptions with 429 meanwhile. Load it now with 1 s of noise (silence is skipped
# without loading the model).
stt=$(head -c 32000 /dev/urandom | curl -s -o /dev/null --max-time 60 -w '%{http_code} %{time_total}' \
  -X POST "$LOCAL/internal/voice/transcribe" -H "$AUTH_HEADER" -H 'Content-Type: application/octet-stream' \
  --data-binary @- || true)
say "STT warm-up: HTTP ${stt% *} in ${stt#* }s"
command -v nvidia-smi >/dev/null && say "GPU: $(nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader)"

if [[ $TUNNEL == 0 ]]; then
  say "worker ready on $LOCAL (no tunnel). Ctrl+C to stop."
  [[ ${#WATCH[@]} -gt 0 ]] && { wait -n "${WATCH[@]}" || true; die "the worker stopped; see $STATE/worker.log"; }
  exit 0
fi

command -v cloudflared >/dev/null || die "cloudflared is not installed"
say "opening the Quick Tunnel ($(cloudflared --version 2>/dev/null | head -1)); log: $STATE/tunnel.log"
cloudflared tunnel --no-autoupdate --url "$LOCAL" > "$STATE/tunnel.log" 2>&1 &
PIDS+=($!); WATCH+=($!)
URL=""
for _ in $(seq 60); do
  URL=$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$STATE/tunnel.log" | head -1 || true)
  [[ -n $URL ]] && break
  kill -0 "${PIDS[-1]}" 2>/dev/null || die "cloudflared exited; see $STATE/tunnel.log"
  sleep 1
done
[[ -n $URL ]] || die "no trycloudflare URL after 60 s; see $STATE/tunnel.log"
echo "$URL" > "$STATE/tunnel-url"

# A brand-new trycloudflare hostname takes a few seconds to exist in DNS. Asking the
# laptop's resolver too early caches "not found" for minutes (seen on 02/12 with the
# ISP resolver), so wait, then check through Cloudflare DNS-over-HTTPS when curl has it.
# Railway's resolver has not cached anything, so the API is not affected.
curl --help all 2>/dev/null | grep -q -- '--doh-url' && CURL_DNS=(--doh-url https://cloudflare-dns.com/dns-query)
sleep 5
for _ in $(seq 30); do
  code=$(curl -s "${CURL_DNS[@]}" -o /dev/null --max-time 10 -w '%{http_code}' -X POST "$URL/internal/voice/speech" || true)
  [[ $code == 401 ]] && break
  sleep 2
done
[[ $code == 401 ]] || die "tunnel did not reach the worker (last HTTP $code)"
say "tunnel reaches the worker and rejects requests without the token (401)"
speak "$LOCAL" "direct "
speak "$URL" "tunnel "
say "if 'first byte' through the tunnel is close to 'total', the tunnel buffers audio (voice still works, starts later)"

if [[ $UPDATE == 1 ]]; then
  command -v railway >/dev/null || die "--update-railway needs the Railway CLI (npm i -g @railway/cli; railway login; railway link)"
  railway variable set "FINTWIN_VOICE_WORKER_URL=$URL" --service "$API_SERVICE"
  say "Railway: FINTWIN_VOICE_WORKER_URL updated on service '$API_SERVICE' (it redeploys in 1–2 min)"
fi

cat <<EOF

  Tunnel URL : $URL   (also in $STATE/tunnel-url)
  Railway api: FINTWIN_VOICE_WORKER_URL=$URL
               FINTWIN_VOICE_WORKER_TOKEN=<contents of $STATE/worker-token, unless overridden>
  Keep this terminal open. Ctrl+C stops the tunnel and the worker; a new run gets a NEW URL.

EOF
wait -n "${WATCH[@]}" || true
die "the worker or the tunnel stopped (logs in $STATE). Run again: the tunnel URL will change."

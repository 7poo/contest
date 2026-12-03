#!/usr/bin/env bash
# Ship the current checkout to Railway: check the deploy contract, upload api and web,
# wait until both deployments finish, then smoke-test the public URL.
# Run it after every merge to main (git pull first). Needs a linked directory (railway link).
#
#   deploy/railway/redeploy.sh [--skip-build] [--only api|web] [--loadtest]
#
#   --skip-build  run check-contract.sh without the local docker build of the web image
#   --only X      upload only one service
#   --loadtest    afterwards run deploy/loadtest/concurrent_users.py with 5 users
#
# A failing pre-deploy migration or healthcheck leaves the previous deployment serving.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
cd "$ROOT"
STATE=${FINTWIN_DEPLOY_STATE:-$HOME/.fintwin}
BUILD=--build ONLY="" LOADTEST=0
while [[ $# -gt 0 ]]; do
  case $1 in
    --skip-build) BUILD=""; shift ;;
    --only) ONLY=${2:?--only needs api or web}; shift 2 ;;
    --loadtest) LOADTEST=1; shift ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
case $ONLY in ""|api|web) ;; *) echo "--only takes api or web" >&2; exit 2 ;; esac

say() { printf '\033[1m[redeploy]\033[0m %s\n' "$*"; }
die() { printf '\033[31m[redeploy] %s\033[0m\n' "$*" >&2; exit 1; }

command -v railway >/dev/null || die "Railway CLI not found: npm i -g @railway/cli"
railway status --json >/dev/null 2>&1 || die "not linked to a Railway project: railway link (or deploy/railway/setup.sh --new <name>)"

deploy/check-contract.sh $BUILD || die "the app no longer matches deploy/: update deploy/ before shipping"

COMMIT=$(git log -1 --format='%h %s' 2>/dev/null | cut -c1-72 || echo "no git")
[[ -z $(git status --porcelain 2>/dev/null) ]] || say "warning: uncommitted changes are uploaded too"
say "shipping: $COMMIT"

declare -A DEP=()
for svc in api web; do
  [[ -z $ONLY || $ONLY == "$svc" ]] || continue
  out=$(railway up --service "$svc" --detach -m "$COMMIT" 2>&1) || die "upload of $svc failed: $out"
  DEP[$svc]=$(grep -oE 'id=[0-9a-f-]{36}' <<<"$out" | head -1 | cut -d= -f2)
  [[ -n ${DEP[$svc]} ]] || die "no deployment id for $svc in: $out"
  say "$svc: deployment ${DEP[$svc]} uploaded"
done

status_of() {  # status_of SERVICE DEPLOYMENT_ID
  railway deployment list --service "$1" --json --limit 20 2>/dev/null | python3 -c '
import json, sys
d = json.load(sys.stdin)
d = d if isinstance(d, list) else d.get("deployments", [])
print(next((x["status"] for x in d if x["id"] == sys.argv[1]), "UNKNOWN"))' "$2" || echo UNKNOWN
}

say "waiting for the build and deploy (usually 2–5 min)"
deadline=$((SECONDS + 1200))
for svc in "${!DEP[@]}"; do
  last=""
  while :; do
    st=$(status_of "$svc" "${DEP[$svc]}")
    [[ $st != "$last" ]] && say "$svc: $st" && last=$st
    case $st in
      SUCCESS) break ;;
      FAILED|CRASHED|REMOVED|SKIPPED)
        die "$svc deployment $st. Logs: railway logs --service $svc --deployment ${DEP[$svc]} (the previous deployment keeps serving)" ;;
    esac
    ((SECONDS < deadline)) || die "timed out waiting for $svc (still $st)"
    sleep 10
  done
done

WEB=$(railway domain list --service web --json 2>/dev/null \
  | python3 -c 'import json,sys; d=json.load(sys.stdin).get("domains") or []; print("https://" + d[0]["domain"] if d else "")' || true)
[[ -n $WEB ]] || die "web has no public domain: deploy/railway/setup.sh"
for path in / /healthz /api/health; do
  code=$(curl -s -o /dev/null --max-time 15 -w '%{http_code}' "$WEB$path" || true)
  [[ $code == 200 ]] || die "$WEB$path returned HTTP $code"
done
say "smoke test OK: $WEB (/, /healthz, /api/health)"

# The worker URL on Railway must be the tunnel that is running now.
if [[ -s $STATE/tunnel-url ]]; then
  current=$(railway variable list --service api --kv 2>/dev/null | sed -n 's/^FINTWIN_VOICE_WORKER_URL=//p')
  if [[ $current != "$(<"$STATE/tunnel-url")" ]]; then
    say "warning: api points at $current but the last tunnel is $(<"$STATE/tunnel-url"): run deploy/laptop/voice-tunnel.sh --update-railway"
  fi
  code=$(curl -s -o /dev/null --max-time 10 -w '%{http_code}' -X POST "$current/internal/voice/speech" || true)
  [[ $code == 401 ]] && say "voice worker reachable through the tunnel" \
    || say "warning: voice worker not reachable ($code); answers fall back to the browser voice"
fi

if [[ $LOADTEST == 1 ]]; then
  python3 deploy/loadtest/concurrent_users.py --base "$WEB/api" --users 5
fi

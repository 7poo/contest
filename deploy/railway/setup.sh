#!/usr/bin/env bash
# One-time Railway setup for the FinTwin demo, done with the Railway CLI instead of the dashboard:
# Postgres + services "api" and "web", Singapore region, 1 replica each, Dockerfile paths,
# pre-deploy migration, healthchecks, restart policy, variables and the public web domain.
#
#   deploy/railway/setup.sh [--new <project-name>]
#
# Before: `railway login`; run deploy/laptop/voice-tunnel.sh once (it writes the worker
# token and the tunnel URL into FINTWIN_DEPLOY_STATE, default ~/.fintwin).
# Without --new the current directory must already be linked (`railway link`).
# After: deploy/railway/redeploy.sh
#
# Secrets: the DeepSeek key comes from $FINTWIN_DEEPSEEK_API_KEY, else from a hidden prompt
# (skipped when the api service already has one). Secrets go through stdin, never argv,
# and are never printed. Safe to run again: it adds only what is missing and re-applies
# the settings and variables without triggering a deploy.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
cd "$ROOT"
STATE=${FINTWIN_DEPLOY_STATE:-$HOME/.fintwin}
# Railway region id for Southeast Asia (Singapore), as reported by `railway service scale`.
REGION=${RAILWAY_REGION_ID:-asia-southeast1-eqsg3a}
NEW=""
while [[ $# -gt 0 ]]; do
  case $1 in
    --new) NEW=${2:?--new needs a project name}; shift 2 ;;
    -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

say() { printf '\033[1m[railway-setup]\033[0m %s\n' "$*"; }
die() { printf '\033[31m[railway-setup] %s\033[0m\n' "$*" >&2; exit 1; }

command -v railway >/dev/null || die "Railway CLI not found: npm i -g @railway/cli"
command -v python3 >/dev/null || die "python3 is required"
railway whoami >/dev/null 2>&1 || die "not logged in: railway login"
[[ -s $STATE/worker-token && -s $STATE/tunnel-url ]] \
  || die "missing $STATE/worker-token or tunnel-url: run deploy/laptop/voice-tunnel.sh first"

if [[ -n $NEW ]]; then
  say "creating project '$NEW' (linked to $ROOT)"
  railway init --name "$NEW" --json >/dev/null
fi
railway status --json >/dev/null 2>&1 || die "this directory is not linked to a Railway project: railway link, or use --new <name>"

# Prints "env=<id>" and one "<service name>=<id>" line per service.
ids() {
  railway status --json | python3 -c '
import json, sys
d = json.load(sys.stdin)
print("env=" + d["environments"]["edges"][0]["node"]["id"])
for e in d["services"]["edges"]:
    print(e["node"]["name"] + "=" + e["node"]["id"])'
}
id_of() { ids | sed -n "s/^$1=//p" | head -1; }

[[ -n $(id_of Postgres) ]] || { say "adding Postgres"; railway add --database postgres --json >/dev/null; }
for svc in api web; do
  [[ -n $(id_of "$svc") ]] || { say "adding service '$svc'"; railway add --service "$svc" --json >/dev/null; }
done
ENV_ID=$(id_of env)
PG_ID=$(id_of Postgres); API_ID=$(id_of api); WEB_ID=$(id_of web)
[[ -n $ENV_ID && -n $PG_ID && -n $API_ID && -n $WEB_ID ]] || die "could not read service ids from railway status"

# `railway environment edit` and `railway service scale` did not reliably drop the default
# US replica (seen 03/12/2026), so the settings go through the public GraphQL API.
instance() {  # instance SERVICE_ID JSON
  local out
  out=$(railway api 'mutation($s:String!,$e:String!,$i:ServiceInstanceUpdateInput!){serviceInstanceUpdate(serviceId:$s,environmentId:$e,input:$i)}' \
    --raw-var "s=$1" --raw-var "e=$ENV_ID" --var "i=$2" 2>&1) || die "service settings failed: $out"
  grep -q '"serviceInstanceUpdate": *true' <<<"$out" || die "service settings failed: $out"
}
ONE_REPLICA="\"multiRegionConfig\":{\"$REGION\":{\"numReplicas\":1}}"
RESTART='"restartPolicyType":"ON_FAILURE","restartPolicyMaxRetries":10'
# The Postgres volume can be only 500 MB and WAL may grow to 1 GB by default, which filled the
# disk on 03/12/2026. Same entrypoint chain as ghcr.io/railwayapp-templates/postgres-ssl:18
# (tini -> wrapper.sh -> postgres) plus a WAL cap.
PG_START='/usr/bin/tini -g -- /usr/local/bin/wrapper.sh postgres -p 5432 -c listen_addresses=* -c max_wal_size=96MB -c min_wal_size=32MB'
say "settings: region $REGION, 1 replica each, Dockerfiles, pre-deploy migration, healthchecks, WAL cap"
instance "$PG_ID" "{$ONE_REPLICA,\"startCommand\":\"$PG_START\"}"
instance "$API_ID" "{$ONE_REPLICA,$RESTART,\"dockerfilePath\":\"Dockerfile.api\",\"preDeployCommand\":[\"alembic -c alembic.ini upgrade head\"],\"healthcheckPath\":\"/health\",\"healthcheckTimeout\":300}"
instance "$WEB_ID" "{$ONE_REPLICA,$RESTART,\"dockerfilePath\":\"deploy/railway/Dockerfile.web\",\"healthcheckPath\":\"/healthz\"}"

say "variables for 'api' (from deploy/railway/api.variables.example)"
mapfile -t KV < <(grep -vE '^[[:space:]]*(#|$)|^FINTWIN_(DEEPSEEK_API_KEY|VOICE_WORKER_URL|VOICE_WORKER_TOKEN)=' deploy/railway/api.variables.example)
railway variable set --service api --skip-deploys "${KV[@]}" "FINTWIN_VOICE_WORKER_URL=$(<"$STATE/tunnel-url")" >/dev/null
tr -d '\n' <"$STATE/worker-token" | railway variable set --service api --skip-deploys --stdin FINTWIN_VOICE_WORKER_TOKEN >/dev/null
if [[ -n ${FINTWIN_DEEPSEEK_API_KEY:-} ]]; then
  printf '%s' "$FINTWIN_DEEPSEEK_API_KEY" | railway variable set --service api --skip-deploys --stdin FINTWIN_DEEPSEEK_API_KEY >/dev/null
elif railway variable list --service api --kv 2>/dev/null | grep -q '^FINTWIN_DEEPSEEK_API_KEY=.'; then
  say "keeping the DeepSeek key already set on 'api'"
else
  read -rsp "DeepSeek API key (hidden, Enter to skip): " key; echo
  [[ -n $key ]] && printf '%s' "$key" | railway variable set --service api --skip-deploys --stdin FINTWIN_DEEPSEEK_API_KEY >/dev/null
  [[ -n $key ]] || say "no DeepSeek key: rule-based answers only, bill photos disabled"
  unset key
fi

say "variables for 'web' (from deploy/railway/web.variables.example)"
mapfile -t KV < <(grep -vE '^[[:space:]]*(#|$)' deploy/railway/web.variables.example)
railway variable set --service web --skip-deploys "${KV[@]}" >/dev/null

WEB_URL=$(railway domain list --service web --json 2>/dev/null \
  | python3 -c 'import json,sys; d=json.load(sys.stdin).get("domains") or []; print("https://" + d[0]["domain"] if d else "")' || true)
if [[ -z $WEB_URL ]]; then
  say "creating the public domain for 'web' (port 8080)"
  WEB_URL=$(railway domain --service web --port 8080 --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["domain"])')
fi
echo "$WEB_URL" >"$STATE/web-url"

cat <<EOF

  Railway is configured. Web: $WEB_URL  (also in $STATE/web-url)
  The api service has no public domain; it is reached only through web on the private network.
  Optional: seal FINTWIN_DEEPSEEK_API_KEY and FINTWIN_VOICE_WORKER_TOKEN in the dashboard (api → Variables → ⋮ → Seal).
  Next: deploy/railway/redeploy.sh

EOF

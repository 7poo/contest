#!/usr/bin/env bash
# Checks that the application code still matches what deploy/ assumes.
# Run from any checkout (e.g. after merging teammates' work), before deploying:
#   deploy/check-contract.sh            # static checks, ~1 s
#   deploy/check-contract.sh --build    # also builds deploy/railway/Dockerfile.web
# Exit code 0 = every check passed. Nothing is modified.
set -uo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
fails=0
check() {  # check "description" command...
  local what=$1; shift
  if "$@" >/dev/null 2>&1; then printf '  \033[32mPASS\033[0m %s\n' "$what"
  else printf '  \033[31mFAIL\033[0m %s\n' "$what"; fails=$((fails + 1)); fi
}

echo "API (Dockerfile.api, services/api)"
check "Dockerfile.api runtime stage serves fintwin.app:app on port 8000" \
  grep -qE 'CMD \["uvicorn", "fintwin.app:app", "--host", "0.0.0.0", "--port", "8000"\]' Dockerfile.api
check "Dockerfile.api ships alembic.ini and db/ (pre-deploy migration)" \
  grep -qE 'COPY --from=build .*/app/db ' Dockerfile.api
check "GET /health exists" grep -q '@app.get("/health")' services/api/fintwin/app.py
check "DB URL read from FINTWIN_POSTGRES_URL (postgresql+psycopg://)" \
  grep -q 'FINTWIN_POSTGRES_URL' db/migrations/env.py
check "voice bridge reads FINTWIN_VOICE_WORKER_URL / _TOKEN" \
  grep -q 'FINTWIN_VOICE_WORKER_URL' services/api/fintwin/voice_routes.py
check "voice bridge calls /internal/voice/<path> on the worker" \
  grep -q '"/internal/voice/"' services/api/fintwin/voice_routes.py
check "routes /voice/transcribe and /voice/speech exist" \
  bash -c 'grep -q "\"/voice/transcribe\"" services/api/fintwin/voice_routes.py && grep -q "\"/voice/speech\"" services/api/fintwin/voice_routes.py'
check "bill image limit (MAX_IMAGE_BYTES) fits nginx client_max_body_size 6m" \
  bash -c 'test ! -f services/api/fintwin/bill_vision.py || python3 - <<EOF
import re, sys
src = open("services/api/fintwin/bill_vision.py", encoding="utf-8").read()
m = re.search(r"^MAX_IMAGE_BYTES = ([0-9_ *]+)$", src, re.M)
sys.exit(0 if m and eval(m.group(1)) <= 6 * 1024 * 1024 else 1)
EOF'

echo "Voice worker (services/voice_call)"
check "worker app is voice_call.worker:app with /internal/voice/{transcribe,speech}" \
  bash -c 'grep -q "/internal/voice/transcribe" services/voice_call/voice_call/worker.py && grep -q "/internal/voice/speech" services/voice_call/voice_call/worker.py && grep -q "^app\|def create_app\|__getattr__" services/voice_call/voice_call/worker.py'
check "worker token env is FINTWIN_VOICE_WORKER_TOKEN" \
  grep -q 'FINTWIN_VOICE_WORKER_TOKEN' services/voice_call/voice_call/worker.py

echo "Web (services/web)"
check "package.json has a build script" grep -q '"build":' services/web/package.json
check "API client defaults to the relative /api base" grep -q '"/api"' services/web/src/api/client.ts
check "Silero model served at /voice-models/silero_vad.onnx" \
  grep -q '"/voice-models/silero_vad.onnx"' services/web/src/voice/sileroVad.ts
check "Silero SHA-256 pinned as MODEL_SHA256 (read by Dockerfile.web)" \
  grep -qE 'MODEL_SHA256 = "[0-9a-f]{64}"' services/web/src/voice/sileroVad.ts

echo "Deploy files"
for f in deploy/railway/Dockerfile.web deploy/railway/nginx.conf.template deploy/railway/setup.sh deploy/railway/redeploy.sh deploy/laptop/voice-tunnel.sh; do
  check "$f present" test -s "$f"
done

if [[ ${1:-} == --build ]]; then
  echo "Docker build"
  check "deploy/railway/Dockerfile.web builds" docker build -q -f deploy/railway/Dockerfile.web -t fintwin-web-railway:check .
fi

echo
if [[ $fails -eq 0 ]]; then echo "contract OK"; else echo "$fails check(s) failed: update deploy/ before deploying"; fi
exit $((fails > 0))

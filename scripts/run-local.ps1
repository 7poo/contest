# Start the API + web dev server for manual testing (voice input included).
#
#   powershell -ExecutionPolicy Bypass -File scripts/run-local.ps1          # keep the local DB
#   powershell -ExecutionPolicy Bypass -File scripts/run-local.ps1 -Reset   # start from an empty DB
#   ... -NoTts     # no spoken replies from the server (browser voice or text only)
#
# Spoken replies use piper-tts, which is GPL-3.0: it is added here only for the local run with
# `uv run --with piper-tts` and is NOT a project dependency (pyproject/uv.lock stay GPL-free).
# Voice model: `uv run --frozen --extra voice python -m fintwin.voice.fetch_models --tts`.
#
# The DB starts empty: no seeded or synthetic data. Open http://127.0.0.1:5173 and click
# "Tao phien demo"; the app's own POST /demo/session creates the only data there is.
# Uses the git-ignored .local/ folder and never touches fintwin.db. Ctrl+C stops both.
param([switch]$Reset, [switch]$NoVoice, [switch]$NoTts)

$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $root
$dir = Join-Path $root ".local"
$db = Join-Path $dir "fintwin-local.db"
New-Item -ItemType Directory -Force $dir | Out-Null
if ($Reset -and (Test-Path $db)) { Remove-Item $db }

$extras = @("--extra", "dev")
if (-not $NoVoice) { $extras += @("--extra", "voice") }
$env:FINTWIN_DB_PATH = $db
$env:FINTWIN_VOICE_MODEL_DIR = Join-Path $root "models\voice"
$env:FINTWIN_VOICE_PRELOAD = "1"  # load the STT model at start, not on the first mic tap
if (-not $NoVoice -and -not (Test-Path (Join-Path $env:FINTWIN_VOICE_MODEL_DIR "silero_vad.onnx"))) {
    Write-Host "voice models missing: run 'uv run --frozen --extra voice python -m fintwin.voice.fetch_models' (voice will answer 503)"
}

$tts = @()
if (-not $NoVoice -and -not $NoTts) { $tts = @("--with", "piper-tts") }
$apiArgs = @("run", "--frozen") + $extras + $tts + @("uvicorn", "fintwin.app:app", "--app-dir", "services/api", "--port", "8000")
$api = Start-Process -FilePath "uv" -ArgumentList $apiArgs -PassThru -NoNewWindow
try {
    $ok = $false
    foreach ($i in 1..60) {
        try { Invoke-WebRequest "http://127.0.0.1:8000/health" -UseBasicParsing -TimeoutSec 2 | Out-Null; $ok = $true; break }
        catch { Start-Sleep -Milliseconds 500 }
    }
    if (-not $ok) { throw "API did not start on :8000" }
    Write-Host ""
    Write-Host "API      http://127.0.0.1:8000/docs   (DB: $db)"
    Write-Host "Web      http://127.0.0.1:5173        (click 'Tao phien demo', then the mic)"
    Write-Host ""
    Set-Location (Join-Path $root "services\web")
    npm run dev
}
finally {
    if ($api -and -not $api.HasExited) {
        # uv starts uvicorn as a child process; stop the whole tree.
        taskkill /PID $api.Id /T /F | Out-Null
    }
}

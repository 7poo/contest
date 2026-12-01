param(
    [int]$WebPort = 5174,
    [int]$ApiPort = 8010,
    [int]$WorkerPort = 8021,
    [ValidateSet('auto', 'turbo-gpu', 'turbo-int8', 'turbo-fp32')]
    [string]$TtsEngine = 'auto',
    [switch]$SkipWarmup
)

$ErrorActionPreference = 'Stop'
$voiceRoot = Split-Path -Parent $PSScriptRoot
$workerPython = Join-Path $voiceRoot 'services/voice_call/.venv/Scripts/python.exe'
$webRoot = Join-Path $voiceRoot 'services/web'
if (-not (Test-Path -LiteralPath $workerPython)) {
    throw 'Install the voice worker environment first. See services/voice_call/README.md.'
}
foreach ($port in @($WebPort, $ApiPort, $WorkerPort)) {
    if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
        throw "Port $port is already in use. Choose a different port."
    }
}
$uvExe = (Get-Command uv).Source
$nodeExe = (Get-Command node).Source
$logDir = Join-Path $env:TEMP ('fintwin-voice-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $logDir | Out-Null
$voiceSettings = @{
    FINTWIN_VOICE_WORKER_TOKEN = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
    FINTWIN_VOICE_WORKER_URL = "http://127.0.0.1:$WorkerPort"
    FINTWIN_VOICE_TTS_ENGINE = $TtsEngine
    FINTWIN_DATABASE_URL = ''
    FINTWIN_POSTGRES_URL = ''
    FINTWIN_DB_PATH = Join-Path $logDir 'demo.db'
    FINTWIN_DEV_API_ORIGIN = "http://127.0.0.1:$ApiPort"
    VITE_FINTWIN_LOCAL_VOICE_ENABLED = '1'
    VITE_FINTWIN_DUPLEX_VOICE_ENABLED = '1'
}
$previous = @{}
foreach ($setting in $voiceSettings.Keys) {
    $previous[$setting] = [Environment]::GetEnvironmentVariable($setting, 'Process')
    [Environment]::SetEnvironmentVariable($setting, $voiceSettings[$setting], 'Process')
}
try {
    $worker = Start-Process $workerPython -ArgumentList @(
        '-m', 'uvicorn', 'voice_call.worker:app', '--host', '127.0.0.1', '--port', $WorkerPort, '--no-access-log'
    ) -WorkingDirectory $voiceRoot -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $logDir 'worker.out') -RedirectStandardError (Join-Path $logDir 'worker.err')

    $apiArguments = @('run', '--frozen')
    if (Test-Path -LiteralPath (Join-Path $voiceRoot '.env')) {
        $apiArguments += @('--env-file', '.env')
    }
    $apiArguments += @('uvicorn', 'fintwin.app:app', '--host', '127.0.0.1', '--port', $ApiPort, '--no-access-log')
    $api = Start-Process $uvExe -ArgumentList $apiArguments -WorkingDirectory $voiceRoot -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $logDir 'api.out') -RedirectStandardError (Join-Path $logDir 'api.err')

    [Environment]::SetEnvironmentVariable('FINTWIN_VOICE_WORKER_TOKEN', $null, 'Process')
    $web = Start-Process $nodeExe -ArgumentList @('node_modules/vite/bin/vite.js', '--port', $WebPort, '--strictPort') `
        -WorkingDirectory $webRoot -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $logDir 'web.out') -RedirectStandardError (Join-Path $logDir 'web.err')

    if (-not $SkipWarmup) {
        $deadline = [DateTime]::UtcNow.AddSeconds(10)
        do {
            $workerReady = Get-NetTCPConnection -LocalPort $WorkerPort -State Listen -ErrorAction SilentlyContinue
            if (-not $workerReady) { Start-Sleep -Milliseconds 150 }
        } while (-not $workerReady -and [DateTime]::UtcNow -lt $deadline)
        if ($workerReady) {
            $workerHeaders = @{ Authorization = "Bearer $($voiceSettings.FINTWIN_VOICE_WORKER_TOKEN)" }
            try {
                Write-Output 'Warming up Zipformer and VieNeu.'
                Invoke-WebRequest "$($voiceSettings.FINTWIN_VOICE_WORKER_URL)/internal/voice/transcribe" `
                    -Method Post -Headers $workerHeaders -ContentType 'application/octet-stream' `
                    -Body ([byte[]]::new(16000)) -TimeoutSec 30 | Out-Null
                Invoke-WebRequest "$($voiceSettings.FINTWIN_VOICE_WORKER_URL)/internal/voice/speech" `
                    -Method Post -Headers $workerHeaders -ContentType 'application/json; charset=utf-8' `
                    -Body (@{ text = 'Xin chào. FinTwin đã sẵn sàng.' } | ConvertTo-Json -Compress) `
                    -TimeoutSec 90 | Out-Null
            } catch {
                Write-Warning 'Voice warmup did not complete. See the worker log. Chat still runs.'
            }
        } else {
            Write-Warning 'The voice worker did not start listening. See the worker log.'
        }
    }
}
finally {
    foreach ($setting in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($setting, $previous[$setting], 'Process')
    }
}
Write-Output "FinTwin voice demo http://127.0.0.1:$WebPort/"
Write-Output "Process IDs: worker $($worker.Id), API launcher $($api.Id), web $($web.Id)"
Write-Output "Logs and isolated demo database: $logDir"

# Local web and API preview. For Zipformer and VieNeu, run start-voice-local.ps1.
param(
    [ValidateRange(1, 65535)][int]$WebPort = 5173,
    [ValidateRange(1, 65535)][int]$ApiPort = 8000
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$local = Join-Path $project '.local'
$web = Join-Path $project 'services/web'
if ($WebPort -eq $ApiPort) { throw 'Use distinct web and API ports.' }
foreach ($port in @($WebPort, $ApiPort)) {
    if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
        throw "Port $port is already in use."
    }
}

New-Item -ItemType Directory -Force -Path $local | Out-Null
$settings = @{
    FINTWIN_DB_PATH = Join-Path $local 'fintwin-local.db'
    FINTWIN_DATABASE_URL = ''
    FINTWIN_POSTGRES_URL = ''
    FINTWIN_DEV_API_ORIGIN = "http://127.0.0.1:$ApiPort"
}
$previous = @{}
foreach ($key in $settings.Keys) {
    $previous[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
    [Environment]::SetEnvironmentVariable($key, $settings[$key], 'Process')
}

try {
    $uv = (Get-Command uv).Source
    $api = Start-Process -FilePath $uv -WorkingDirectory $project -WindowStyle Hidden -PassThru `
        -ArgumentList @('run','--frozen','uvicorn','fintwin.app:app','--host','127.0.0.1','--port',$ApiPort) `
        -RedirectStandardOutput (Join-Path $local 'api.stdout.log') `
        -RedirectStandardError (Join-Path $local 'api.stderr.log')
    $ready = $false
    $deadline = [DateTime]::UtcNow.AddSeconds(25)
    while (!$api.HasExited -and [DateTime]::UtcNow -lt $deadline) {
        try {
            $ready = (Invoke-WebRequest -Uri "$($settings.FINTWIN_DEV_API_ORIGIN)/health" `
                -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200
            if ($ready) { break }
        } catch {
            Start-Sleep -Milliseconds 300
        }
    }
    if (!$ready) { throw 'API did not start. See .local/api.stderr.log.' }
    Push-Location $web
    try {
        npm.cmd run dev -- --port $WebPort --strictPort
        if ($LASTEXITCODE -ne 0) { throw 'Web server exited with an error.' }
    } finally {
        Pop-Location
    }
} finally {
    if ($api -and !$api.HasExited) { taskkill.exe /PID $api.Id /T /F | Out-Null }
    foreach ($key in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($key, $previous[$key], 'Process')
    }
}

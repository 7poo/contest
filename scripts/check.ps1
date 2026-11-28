$ErrorActionPreference = 'Stop'
uv run --frozen --extra dev python -m pytest -q
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
uv run --frozen --extra dev ruff check .
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host 'Backend gates passed.'


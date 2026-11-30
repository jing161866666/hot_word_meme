$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$logDir = Join-Path $root "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$py = (Get-Command python).Source
$output = & $py -m hotmeme weekly 2>&1 | Out-String
$code = $LASTEXITCODE
Add-Content -Path (Join-Path $logDir "task_weekly.log") -Value $output -Encoding UTF8
exit $code

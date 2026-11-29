$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$logDir = Join-Path $root "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$py = (Get-Command python).Source
& $py -m hotmeme weekly *>> (Join-Path $logDir "task_weekly.log")
exit $LASTEXITCODE

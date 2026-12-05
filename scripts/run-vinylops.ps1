# VinylOps wrapper - usage: run-vinylops.ps1 briefing|watch
param([string]$Cmd = "briefing")
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:PYTHONIOENCODING = 'utf-8'; $env:PYTHONUTF8 = '1'
$logDir = Join-Path $root "data\logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir ("{0}-{1}.log" -f $Cmd, (Get-Date -Format yyyyMMdd))
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = (Get-Command py -ErrorAction SilentlyContinue).Source }
for ($i = 1; $i -le 2; $i++) {
  "=== $(Get-Date -Format s) $Cmd attempt $i ===" | Out-File $log -Append -Encoding utf8
  & $py vinyl.py $Cmd *>&1 | Out-File $log -Append -Encoding utf8
  $rc = $LASTEXITCODE
  "exit $rc" | Out-File $log -Append -Encoding utf8
  if ($rc -eq 0) { break }
  if ($i -eq 1) { Start-Sleep -Seconds 120 }
}
exit $rc

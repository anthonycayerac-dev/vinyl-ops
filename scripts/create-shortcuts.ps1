$root = Split-Path -Parent $PSScriptRoot
$desk = [Environment]::GetFolderPath('Desktop')
function UrlFile($name, $target) {
  $p = Join-Path $desk "$name.url"
  $uri = ([Uri]$target).AbsoluteUri
  "[InternetShortcut]`r`nURL=$uri`r`n" | Set-Content -LiteralPath $p -Encoding ASCII
  $p
}
UrlFile "VinylOps Desk" "$root\data\desk.html"
UrlFile "VinylOps Notifications" "$root\data\notifications.html"
$sh = New-Object -ComObject WScript.Shell
$lnk = Join-Path $desk "VinylOps - Mettre à jour.lnk"
$s = $sh.CreateShortcut($lnk)
$s.TargetPath = "$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe"
$s.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$root\scripts\run-vinylops.ps1`" briefing"
$s.WorkingDirectory = $root
$s.WindowStyle = 7
$s.Description = "Lance le briefing VinylOps (sync Discogs, alertes, desk)"
$s.Save()
$lnk

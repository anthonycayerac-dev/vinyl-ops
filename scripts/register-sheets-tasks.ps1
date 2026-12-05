$root = Split-Path -Parent $PSScriptRoot
$ps1 = Join-Path $PSScriptRoot "run-vinylops.ps1"
$user = "$env:USERDOMAIN\$env:USERNAME"
$pr = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$a1 = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$ps1`" orders-sync" -WorkingDirectory $root
$s1 = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "VinylOps commandes" -Action $a1 -Trigger (New-ScheduledTaskTrigger -Daily -At 07:45) -Settings $s1 -Principal $pr -Force | Out-Null
$a2 = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$ps1`" collection-valo" -WorkingDirectory $root
$s2 = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 4) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "VinylOps collection" -Action $a2 -Trigger (New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At 07:00) -Settings $s2 -Principal $pr -Force | Out-Null
Get-ScheduledTask -TaskName "VinylOps c*" | % { "{0} | {1} | next {2}" -f $_.TaskName, $_.State, (Get-ScheduledTaskInfo $_).NextRunTime }

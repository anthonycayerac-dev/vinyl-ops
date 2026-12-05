$root = Split-Path -Parent $PSScriptRoot
$ps1 = Join-Path $PSScriptRoot "run-vinylops.ps1"
$set = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1) -MultipleInstances IgnoreNew
$user = "$env:USERDOMAIN\$env:USERNAME"
$pr = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$a1 = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$ps1`" briefing" -WorkingDirectory $root
$t1 = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Thursday,Sunday -At 08:00
Register-ScheduledTask -TaskName "VinylOps briefing" -Action $a1 -Trigger $t1 -Settings $set -Principal $pr -Force | Out-Null
$a2 = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$ps1`" watch" -WorkingDirectory $root
$t2 = New-ScheduledTaskTrigger -Daily -At 08:00
$t2.Repetition = (New-ScheduledTaskTrigger -Once -At 08:00 -RepetitionInterval (New-TimeSpan -Minutes 30) -RepetitionDuration (New-TimeSpan -Hours 15)).Repetition
$set2 = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 20) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "VinylOps watch" -Action $a2 -Trigger $t2 -Settings $set2 -Principal $pr -Force | Out-Null
Get-ScheduledTask -TaskName "VinylOps*" | % { "{0} | {1} | next {2}" -f $_.TaskName, $_.State, (Get-ScheduledTaskInfo $_).NextRunTime }

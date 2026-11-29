# 注册 Windows 计划任务：每天 08:00 采集，每周一 08:20 生成周报
# 用法（普通 PowerShell 即可，不需要管理员）：
#   powershell -ExecutionPolicy Bypass -File .\scripts\install_tasks.ps1
# 可选参数：
#   -DailyTime "08:00" -WeeklyDay Monday -WeeklyTime "08:20" -RunNow

param(
    [string]$DailyTime = "08:00",
    [string]$WeeklyDay = "Monday",
    [string]$WeeklyTime = "08:20",
    [switch]$RunNow
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$ps = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
if (-not (Test-Path $ps)) { $ps = "powershell.exe" }

$actionDaily = New-ScheduledTaskAction `
    -Execute $ps `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$root\scripts\run_daily.ps1`"" `
    -WorkingDirectory $root

$actionWeekly = New-ScheduledTaskAction `
    -Execute $ps `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$root\scripts\run_weekly.ps1`"" `
    -WorkingDirectory $root

$triggerDaily = New-ScheduledTaskTrigger -Daily -At $DailyTime
$triggerWeekly = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $WeeklyDay -At $WeeklyTime

$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName "HotMeme-Daily" `
    -Action $actionDaily -Trigger $triggerDaily -Settings $settings -Force `
    -Description "热梗雷达：每天 $DailyTime 采集百度/B站/微博/小红书热词" | Out-Null

Register-ScheduledTask -TaskName "HotMeme-Weekly" `
    -Action $actionWeekly -Trigger $triggerWeekly -Settings $settings -Force `
    -Description "热梗雷达：每周$WeeklyDay $WeeklyTime 汇总候选热梗并检索用例" | Out-Null

Write-Host "已注册计划任务："
Get-ScheduledTask -TaskName "HotMeme-*" | Select-Object TaskName, State | Format-Table -AutoSize

if ($RunNow) {
    Start-ScheduledTask -TaskName "HotMeme-Daily"
    Write-Host "已立即触发一次每日采集，日志见 $root\logs\task_daily.log"
}

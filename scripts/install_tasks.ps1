# 注册 Windows 计划任务：每天 08:00 / 13:00 / 19:00 采集，每周一 08:20 生成周报
# 用法（普通 PowerShell 即可，不需要管理员）：
#   powershell -ExecutionPolicy Bypass -File .\scripts\install_tasks.ps1
# 可选参数：
#   -DailyTimes "08:00,13:00,19:00" -WeeklyDay Monday -WeeklyTime "08:20" -RunNow

param(
    [string]$DailyTimes = "08:00,13:00,19:00",
    [string]$WeeklyDay = "Monday",
    [string]$WeeklyTime = "08:20",
    [switch]$RunNow
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$pythonw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source
if (-not $pythonw) { $pythonw = (Get-Command python -ErrorAction Stop).Source }

$actionDaily = New-ScheduledTaskAction `
    -Execute $pythonw `
    -Argument "-m hotmeme daily" `
    -WorkingDirectory $root

$actionWeekly = New-ScheduledTaskAction `
    -Execute $pythonw `
    -Argument "-m hotmeme weekly" `
    -WorkingDirectory $root

$dailyTriggers = @()
foreach ($t in $DailyTimes.Split(",")) {
    $dailyTriggers += New-ScheduledTaskTrigger -Daily -At $t.Trim()
}
$triggerWeekly = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $WeeklyDay -At $WeeklyTime

$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName "HotMeme-Daily" `
    -Action $actionDaily -Trigger $dailyTriggers -Settings $settings -Force `
    -Description "热梗雷达：每天 $DailyTimes 采集并追加候选热词表" | Out-Null

Register-ScheduledTask -TaskName "HotMeme-Weekly" `
    -Action $actionWeekly -Trigger $triggerWeekly -Settings $settings -Force `
    -Description "热梗雷达：每周$WeeklyDay $WeeklyTime 汇总上一周热梗并补齐用例" | Out-Null

Write-Host "已注册计划任务："
Get-ScheduledTask -TaskName "HotMeme-*" | Select-Object TaskName, State | Format-Table -AutoSize

if ($RunNow) {
    Start-ScheduledTask -TaskName "HotMeme-Daily"
    Write-Host "已立即触发一次每日采集，日志见 $root\logs\hotmeme.log"
}

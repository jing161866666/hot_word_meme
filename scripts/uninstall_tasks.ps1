# 卸载计划任务
$ErrorActionPreference = "SilentlyContinue"
foreach ($name in @("HotMeme-Daily", "HotMeme-Weekly")) {
    if (Get-ScheduledTask -TaskName $name) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Write-Host "已删除任务：$name"
    }
}

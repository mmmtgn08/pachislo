# Windows タスクスケジューラに定期実行を登録する
# 使い方:  powershell -ExecutionPolicy Bypass -File .\scripts\register_tasks.ps1
# 解除:    powershell -ExecutionPolicy Bypass -File .\scripts\register_tasks.ps1 -Remove
param([switch]$Remove)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$TaskName = "NASA Shorts Cycle"

if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "タスクを削除しました: $TaskName"
    exit 0
}
if (-not (Test-Path "$Root\.venv\Scripts\python.exe")) {
    Write-Host "先に scripts\setup_windows.ps1 を実行してください。" -ForegroundColor Red; exit 1
}

$action = New-ScheduledTaskAction -Execute "$Root\run_cycle.bat" -WorkingDirectory $Root
# 15分ごと（ログオン中）。PC の再起動後はログオン時に再開。
$every = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 15) -RepetitionDuration (New-TimeSpan -Days 3650)
$logon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 2)
# パスワード不要の「ログオン中のみ実行」。VOICEVOX はログオン中のユーザーで動かすため。
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($every, $logon) -Settings $settings `
    -Principal $principal -Description "NASA Shorts: 素材収集・動画作成・承認済み動画の投稿・統計取得" -Force | Out-Null
Write-Host "登録しました: $TaskName（15分ごと＋ログオン時）" -ForegroundColor Green

# デスクトップに管理画面のショートカット
$desk = [Environment]::GetFolderPath("Desktop")
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut("$desk\NASA Shorts 管理画面.lnk")
$lnk.TargetPath = "$Root\start_dashboard.bat"
$lnk.WorkingDirectory = $Root
$lnk.Save()
Write-Host "デスクトップに「NASA Shorts 管理画面」を作成しました"
Write-Host ""
Write-Host "注意: 自動投稿は 管理画面 → 設定 で「自動実行」を ON にするまで動きません（初期値 OFF）。"

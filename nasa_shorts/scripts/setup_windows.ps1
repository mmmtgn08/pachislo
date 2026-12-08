# NASA Shorts セットアップ（Windows / PowerShell）
# 使い方: このフォルダで PowerShell を開き、次を実行
#   powershell -ExecutionPolicy Bypass -File .\scripts\setup_windows.ps1
# 費用は発生しません（Python / FFmpeg / VOICEVOX はすべて無料）。
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
Write-Host "== NASA Shorts セットアップ ==" -ForegroundColor Cyan
Write-Host "フォルダ: $Root"

function Ask($msg) { (Read-Host "$msg [y/N]") -match '^(y|Y)' }

# 1) Python 3.10 以上
$py = $null
try { $v = & py -3 -c "import sys;print('%d.%d'%sys.version_info[:2])" 2>$null; if ($v) { $py = "py -3" } } catch {}
if (-not $py) {
    Write-Host "Python が見つかりません。" -ForegroundColor Yellow
    if (Ask "winget で Python 3.12 をインストールしますか？") {
        winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
        Write-Host "インストール後、PowerShell を開き直してもう一度このスクリプトを実行してください。"
    }
    exit 1
}
$ver = [version](& py -3 -c "import sys;print('%d.%d'%sys.version_info[:2])")
if ($ver -lt [version]"3.10") { Write-Host "Python 3.10 以上が必要です（現在 $ver）" -ForegroundColor Red; exit 1 }
Write-Host "Python $ver OK"

# 2) 仮想環境とライブラリ
if (-not (Test-Path ".venv\Scripts\python.exe")) { & py -3 -m venv .venv }
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
Write-Host "ライブラリ OK"

# 3) FFmpeg
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Host "FFmpeg が見つかりません。" -ForegroundColor Yellow
    if (Ask "winget で FFmpeg（Gyan.FFmpeg）をインストールしますか？") {
        winget install -e --id Gyan.FFmpeg --accept-package-agreements --accept-source-agreements
        Write-Host "インストール後は PowerShell を開き直すと ffmpeg が使えるようになります。"
    }
} else { Write-Host "FFmpeg OK" }

# 4) VOICEVOX（手動インストール）
$vv = @("$env:LOCALAPPDATA\Programs\VOICEVOX\vv-engine\run.exe", "$env:LOCALAPPDATA\Programs\VOICEVOX\run.exe",
        "$env:ProgramFiles\VOICEVOX\vv-engine\run.exe")
if (-not ($vv | Where-Object { Test-Path $_ })) {
    Write-Host "VOICEVOX が見つかりません。公式サイトからインストールしてください（無料）:" -ForegroundColor Yellow
    Write-Host "  https://voicevox.hiroshiba.jp/  →「ダウンロード」→ Windows / CPU版（GPUがあれば GPU版）"
    Write-Host "  インストール後、利用規約と使う話者のキャラクター規約を確認してください。"
} else { Write-Host "VOICEVOX OK（動画作成時に自動で起動します）" }

# 5) データフォルダ作成と環境チェック
& .\.venv\Scripts\python.exe -m nss init
Write-Host ""
Write-Host "== 環境チェック（Phase 1）==" -ForegroundColor Cyan
& .\.venv\Scripts\python.exe -m nss check
Write-Host ""
Write-Host "次の手順: docs\SETUP_YOUTUBE.md を読んで YouTube 連携を設定 → scripts\register_tasks.ps1 で自動実行を登録"

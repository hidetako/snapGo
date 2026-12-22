# 組み立てたインストーラーを、この Windows に実際に入れて確かめる（CI 用。手元の PC では実行しない）。
#   1. 旧名 SnipNote の残りがある PC に入れる → 残りが片付き、SnapGo が 1 つだけ常駐する
#   2. アプリ自身の更新処理で上書きする → 前の版の部品が消え、起動し直される
#   3. アンインストールする → アプリは消え、同じフォルダーにあった無関係なファイルは残る
$ErrorActionPreference = 'Stop'
if (-not $env:GITHUB_ACTIONS) { throw 'CI 用のスクリプトです（SnapGo を入れ替え・削除します）' }

function Check([string]$what, [bool]$ok) {
  if (-not $ok) {
    Write-Host '---- snapgo.log'; Get-Content $log -ErrorAction SilentlyContinue | Select-Object -Last 40
    throw "NG: $what"
  }
  Write-Host "ok: $what"
}
function WaitFor([scriptblock]$cond, [int]$sec = 30) {
  $end = (Get-Date).AddSeconds($sec)
  while ((Get-Date) -lt $end) { if (& $cond) { return $true }; Start-Sleep -Milliseconds 500 }
  return $false
}
function Run([string]$exe, [string[]]$options, [int]$sec = 120) {
  # Start-Process -Wait は使わない（起動された常駐 SnapGo の終了まで待ってしまう）
  $p = Start-Process $exe -ArgumentList $options -PassThru
  if (-not $p.WaitForExit($sec * 1000)) { throw "$(Split-Path $exe -Leaf) が $sec 秒で終わりません" }
}
function Running { @(Get-Process SnapGo -ErrorAction SilentlyContinue) }
function LogHas([string]$text) { (Test-Path $log) -and [bool](Select-String -Path $log -Pattern $text -SimpleMatch -Quiet -ErrorAction SilentlyContinue) }

$setup = (Get-Item dist\SnapGo-Setup-*.exe).FullName
$app = Join-Path $env:LOCALAPPDATA 'Programs\SnapGo'
$log = Join-Path $env:LOCALAPPDATA 'SnapGo\snapgo.log'
$startup = [Environment]::GetFolderPath('Startup')
$programs = [Environment]::GetFolderPath('Programs')

# 1. 旧名の残りがある状態で、新規インストール
$old = Join-Path $env:LOCALAPPDATA 'Programs\SnipNote'
New-Item -ItemType Directory -Force $old, (Join-Path $programs 'SnipNote') | Out-Null
Set-Content (Join-Path $old 'SnipNote.exe') 'old'
Set-Content (Join-Path $startup 'SnipNote.lnk') 'old'
Run $setup '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-'
Check 'インストールされた' (Test-Path (Join-Path $app 'SnapGo.exe'))
Check 'スタートメニューとスタートアップに登録された' ((Test-Path (Join-Path $programs 'SnapGo\SnapGo.lnk')) -and (Test-Path (Join-Path $startup 'SnapGo.lnk')))
Check '旧 SnipNote の残りが片付いた' (-not ((Test-Path $old) -or (Test-Path (Join-Path $programs 'SnipNote')) -or (Test-Path (Join-Path $startup 'SnipNote.lnk'))))
Check '常駐して、ホットキーを待ち受けた' (WaitFor { (Running).Count -eq 1 -and ((LogHas 'hotkey method: RegisterHotKey') -or (LogHas 'hotkey method: KeyboardHook')) })

# 2. アプリ自身の更新処理で上書き
Set-Content (Join-Path $app '_internal\stale.txt') 'old part'
Set-Content (Join-Path $app 'my-notes.txt') 'not ours'
$before = (Running)[0].Id
$tmp = Join-Path $env:TEMP 'SnapGo 更新テスト 100%'      # 日本語・空白・記号のある場所からでも動くこと
New-Item -ItemType Directory -Force $tmp | Out-Null
Copy-Item $setup $tmp
$env:SMOKE_SETUP = Join-Path $tmp (Split-Path $setup -Leaf)
python -c "import os, updater; raise SystemExit(updater.launch_installer(os.environ['SMOKE_SETUP']).wait(180))"
Check '更新スクリプトが終わった' ($LASTEXITCODE -eq 0)
Check '新しいプロセスで起動し直された' (WaitFor { (Running).Count -ge 1 -and (Running).Id -notcontains $before })
Start-Sleep -Seconds 8
Check '二重に常駐していない' ((Running).Count -eq 1)
Check '前の版の部品が残っていない' (-not (Test-Path (Join-Path $app '_internal\stale.txt')))

# キーを送って、キャプチャが始まるかを見る。この環境は PrintScreen の設定が未設定（= Snipping Tool に割り当て）なので、
# 「入れた直後の Windows 11」と同じ条件になる
Add-Type -Namespace Smoke -Name Key -MemberDefinition '[DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, System.UIntPtr extra);'
function Press([byte[]]$keys) {
  foreach ($k in $keys) { [Smoke.Key]::keybd_event($k, 0, 0, [UIntPtr]::Zero) }
  [array]::Reverse($keys)
  foreach ($k in $keys) { [Smoke.Key]::keybd_event($k, 0, 2, [UIntPtr]::Zero) }
}
Press 0x2C
$shot = WaitFor { LogHas 'capture: ' } 8
Write-Host "info: PrintScreen でキャプチャが始まった = $shot"
# 対照: 取り合いの無いキーなら届くか
(Running) | Stop-Process -Force; Start-Sleep -Seconds 1
Remove-Item $log
Start-Process (Join-Path $app 'SnapGo.exe') -ArgumentList '--tray', '--hotkey', 'ctrl+alt+f9'
[void](WaitFor { LogHas 'hotkey method' })
Press 0x11, 0x12, 0x78
Write-Host "info: Ctrl+Alt+F9 でキャプチャが始まった = $(WaitFor { LogHas 'capture: ' } 8)"
Write-Host "info: 画面 = $((Get-Process explorer -ErrorAction SilentlyContinue).Count) explorer, session $((Get-Process -Id $PID).SessionId)"
Check 'エラーが記録されていない' (-not (LogHas 'unhandled exception') -and -not (LogHas 'capture failed'))

# 3. アンインストール
Run (Join-Path $app 'unins000.exe') '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART'
Check 'アンインストールされた' (WaitFor { -not (Test-Path (Join-Path $app 'SnapGo.exe')) -and -not (Test-Path (Join-Path $app '_internal')) })
Check '無関係なファイルは残った' (Test-Path (Join-Path $app 'my-notes.txt'))
Check '常駐が止まった' ((Running).Count -eq 0)
Write-Host '---- snapgo.log'; Get-Content $log

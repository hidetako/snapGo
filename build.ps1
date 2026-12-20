<#
  SnapGo Windows ビルドスクリプト
    .\build.ps1               exe + インストーラー + SHA256SUMS.txt を dist\ に作成
    .\build.ps1 -NoInstaller  PyInstaller の exe のみ
  必要: Python 3.10+, Inno Setup 6 (winget install JRSoftware.InnoSetup)
#>
param([switch]$NoInstaller)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$m = Select-String -Path snapgo.py -Pattern '^__version__\s*=\s*"([^"]+)"'
if (-not $m) { throw "snapgo.py に __version__ がありません" }
$version = $m.Matches[0].Groups[1].Value
Write-Host "== SnapGo v$version =="

python -m pip install --upgrade pip | Out-Null
python -m pip install -r requirements.txt pyinstaller | Out-Null

Remove-Item build, dist -Recurse -Force -ErrorAction SilentlyContinue
python -m PyInstaller --noconfirm --clean --windowed --onedir `
  --name SnapGo --icon assets\snapgo.ico `
  --exclude-module tkinter `
  snapgo.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
Write-Host "exe: dist\SnapGo\SnapGo.exe"

# 発行元の署名(CI で署名の道具がそろっているときだけ。手元のビルドでは何もしない)
& (Join-Path $PSScriptRoot ".github\scripts\sign-files.ps1") "dist\SnapGo\SnapGo.exe"
if ($LASTEXITCODE -ne 0) { throw "signing SnapGo.exe failed" }

if ($NoInstaller) { exit 0 }

$candidates = @(
  (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
  (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe"),
  (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
)
$iscc = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue; if ($cmd) { $iscc = $cmd.Source } }
if (-not $iscc) { throw "Inno Setup 6 が見つかりません。先に  winget install JRSoftware.InnoSetup  を実行してください" }

# 署名の道具があれば、インストーラーとアンインストーラーにも署名させる
$signArgs = @()
if ($env:ISCC_SIGN) { $signArgs = @($env:ISCC_SIGN, "/DSignToolName=artifactsign") }
& $iscc @signArgs "/DAppVersion=$version" "/Qp" installer\snapgo.iss
if ($LASTEXITCODE -ne 0) { throw "ISCC failed" }

$setupName = "SnapGo-Setup-$version.exe"
$setup = Join-Path "dist" $setupName
& (Join-Path $PSScriptRoot ".github\scripts\sign-files.ps1") -VerifyOnly $setup
if ($LASTEXITCODE -ne 0) { throw "the installer is not signed correctly" }
$hash = (Get-FileHash $setup -Algorithm SHA256).Hash.ToLower()
"$hash  $setupName" | Set-Content -Encoding ascii (Join-Path "dist" "SHA256SUMS.txt")
Write-Host "installer: $setup"
Write-Host "sha256:    $hash"

; SnapGo - Inno Setup 6 script
; build.ps1 から  ISCC.exe /DAppVersion=x.y.z installer\snapgo.iss  で呼ばれる
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "SnapGo"
#define AppExe "SnapGo.exe"
#define AppPublisher "SnapGo"
#define AppURL "https://github.com/hidetako/snapgo"

[Setup]
AppId={{6F1B7C1E-6D1B-4E7A-9C2B-5D2F3A8B9E01}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
AppUpdatesURL={#AppURL}
; ユーザー単位インストール (UAC 不要 → 自動更新をサイレントで実行できる)
PrivilegesRequired=lowest
DefaultDirName={userpf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; 旧名 SnipNote から上書きしたとき、スタートメニューのフォルダー名を引き継がない
UsePreviousGroup=no
OutputDir=..\dist
OutputBaseFilename={#AppName}-Setup-{#AppVersion}
SetupIconFile=..\assets\snapgo.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no
MinVersion=10.0
; 発行元の署名(CI だけ。build.ps1 が /Sartifactsign=… と /DSignToolName=artifactsign を渡したときに効く)。
; インストーラーとアンインストーラーの両方に付く。手元のビルドでは付かない
#ifdef SignToolName
SignTool={#SignToolName}
SignedUninstaller=yes
#endif

[Languages]
Name: "japanese"; MessagesFile: "compiler:Languages\Japanese.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "startup"; Description: "サインイン時に自動起動する（PrintScreen キーでキャプチャ）"; GroupDescription: "起動:"
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; 前の版の部品。新しい版で無くなったファイルが残らないように
Type: filesandordirs; Name: "{app}\_internal"
; 旧名 SnipNote (v1.1.x) の残り。残っていると、サインイン時に両方が起動して PrintScreen を取り合う
Type: files; Name: "{app}\SnipNote.exe"
Type: filesandordirs; Name: "{userpf}\SnipNote"; Check: InstalledElsewhere
Type: filesandordirs; Name: "{userprograms}\SnipNote"
Type: files; Name: "{userstartup}\SnipNote.lnk"
Type: files; Name: "{userdesktop}\SnipNote.lnk"

[Files]
Source: "..\dist\SnapGo\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; Parameters: "--tray"; WorkingDir: "{app}"
Name: "{group}\{#AppName} を1回だけ起動"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{userstartup}\{#AppName}"; Filename: "{app}\{#AppExe}"; Parameters: "--tray"; WorkingDir: "{app}"; Tasks: startup
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Parameters: "--tray"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
; 通常インストール: 完了画面のチェックボックスで起動
Filename: "{app}\{#AppExe}"; Parameters: "--tray"; Description: "{#AppName} を起動する"; Flags: nowait postinstall skipifsilent
; サイレント(自動更新)時も起動する。更新前の SnapGo が用意する apply_update.cmd も起動を試みるが、
; アプリ側の二重起動防止で 1 つだけ残る
Filename: "{app}\{#AppExe}"; Parameters: "--tray"; Flags: nowait; Check: WizardSilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM {#AppExe}"; Flags: runhidden; RunOnceId: "KillSnapGo"

[UninstallDelete]
; {app} を丸ごと消さない（既存のフォルダーをインストール先に選んだ場合、無関係なファイルまで消えるため）
Type: filesandordirs; Name: "{app}\_internal"
Type: dirifempty; Name: "{app}"

[Code]
// 旧名のフォルダーに上書きインストールしている場合は、そのフォルダーを消さない
function InstalledElsewhere: Boolean;
begin
  Result := CompareText(ExpandConstant('{userpf}\SnipNote'), RemoveBackslashUnlessRoot(ExpandConstant('{app}'))) <> 0;
end;

// 更新・再インストール時に常駐中の SnapGo を終了させる
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#AppExe}', '', SW_HIDE,
       ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM SnipNote.exe', '', SW_HIDE,
       ewWaitUntilTerminated, ResultCode);
  Sleep(800);
  Result := '';
end;

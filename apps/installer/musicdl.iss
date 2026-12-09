; MusicDL 桌面版安装包配置
; 用法: ISCC.exe apps\installer\musicdl.iss

#define AppName "MusicDL"
#define AppNameCN "MusicDL 桌面版"
#define AppVersion "2.14.3"
#define AppPublisher "hulili806327"
#define AppURL "https://github.com/hulili806327/musicdl"
#define SourceDir "..\..\dist\MusicDL"

[Setup]
AppId={{8F3A6C21-4B7D-4E52-9C1A-2D4E6F8A1B03}
AppName={#AppNameCN}
AppVersion={#AppVersion}
AppVerName={#AppNameCN} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
AppUpdatesURL={#AppURL}
DefaultDirName={autopf}\MusicDL
DefaultGroupName={#AppNameCN}
DisableProgramGroupPage=yes
LicenseFile=NOTICE.txt
OutputDir=..\..\release
OutputBaseFilename=MusicDL_Setup_{#AppVersion}
SetupIconFile=..\desktop\icon.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
ArchitecturesAllowed=x64compatible
UninstallDisplayIcon={app}\MusicDL.exe
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "NOTICE.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppNameCN}"; Filename: "{app}\MusicDL.exe"
Name: "{autodesktop}\{#AppNameCN}"; Filename: "{app}\MusicDL.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\MusicDL.exe"; Description: "{cm:LaunchProgram,{#AppNameCN}}"; Flags: nowait postinstall skipifsilent

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#ifndef AppSource
  #define AppSource "..\dist\Zyros"
#endif

[Setup]
AppId={{8D6E7B42-3C9E-4A2E-9F5B-7D4F12E9C101}
AppName=Zyros
AppVersion={#AppVersion}
AppPublisher=ArtovyAPPS
AppPublisherURL=https://github.com/erpovy/zyros
AppSupportURL=https://github.com/erpovy/zyros/releases
AppUpdatesURL=https://github.com/erpovy/zyros/releases
DefaultDirName={localappdata}\Programs\Zyros
DefaultGroupName=Zyros
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist\release
OutputBaseFilename=ZyrosSetup-{#AppVersion}
SetupIconFile=..\zyros\hud\zyros.ico
UninstallDisplayIcon={app}\Zyros.exe
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
RestartApplications=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#AppSource}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Zyros"; Filename: "{app}\Zyros.exe"; IconFilename: "{app}\Zyros.exe"
Name: "{group}\Zyros Bağımlılık Kurulumu"; Filename: "{app}\Zyros.exe"; Parameters: "--setup"; IconFilename: "{app}\Zyros.exe"
Name: "{group}\Zyros'u Kaldır"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Zyros"; Filename: "{app}\Zyros.exe"; IconFilename: "{app}\Zyros.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Zyros.exe"; Description: "Zyros'u şimdi başlat (kurulum ekranını açar)"; Flags: nowait postinstall skipifsilent

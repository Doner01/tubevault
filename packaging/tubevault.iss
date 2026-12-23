; Inno Setup script to build TubeVault-Setup.exe for Windows 10/11 (x64).
; Build locally with:
;   winget install JRSoftware.InnoSetup
;   iscc /DAppVersion=0.1.0 packaging\tubevault.iss

#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif

#define AppName "TubeVault"
#define AppExe "tubevault-gui.exe"

[Setup]
AppId={{8F3B0F92-3E4C-4D5D-B2F7-7B7A9E62F4A1}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=TubeVault
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=TubeVault-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#AppExe}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\tubevault\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

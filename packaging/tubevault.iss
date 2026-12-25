; Inno Setup script to build TubeVault-Setup.exe for Windows 10/11 (x64).
; Build locally with:
;   winget install JRSoftware.InnoSetup
;   uv run pyinstaller --noconfirm --clean packaging/tubevault.spec
;   iscc /DAppVersion=X.Y.Z packaging\tubevault.iss
; The version is the one in pyproject.toml. There is no default, so a stale one can't be shipped.

#ifndef AppVersion
  #error Pass the version: iscc /DAppVersion=X.Y.Z packaging\tubevault.iss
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

[InstallDelete]
; An upgrade must not leave libraries of the previous version beside the new ones.
; Only the program's own folder is removed. The library, the settings and the database are
; not in {app}, and there is no [UninstallDelete], so installing and uninstalling keep them.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\tubevault\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

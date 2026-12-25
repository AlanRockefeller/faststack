; The Windows installer, for Inno Setup 6.3 or newer.
; Build it with: python packaging/build_installer.py
;
; It installs for the current user only and never needs administrator rights.
; Settings are in %APPDATA%\faststack, which neither the installer nor the
; uninstaller touches.

#ifndef AppVersion
  #error Run packaging/build_installer.py, which passes the version from pyproject.toml
#endif

[Setup]
; Never change AppId: it is how an upgrade finds the version it replaces.
AppId={{32A3CB63-3893-42D7-A20D-E246A4996CB9}
AppName=FastStack
AppVersion={#AppVersion}
AppVerName=FastStack {#AppVersion}
AppPublisher=Alan Rockefeller
AppPublisherURL=https://github.com/AlanRockefeller/faststack
AppSupportURL=https://github.com/AlanRockefeller/faststack/issues
AppUpdatesURL=https://github.com/AlanRockefeller/faststack/releases
VersionInfoVersion={#NumericVersion}
VersionInfoProductTextVersion={#AppVersion}
UninstallDisplayName=FastStack
UninstallDisplayIcon={app}\FastStack.exe
SetupIconFile={#SourcePath}\..\faststack\icons\faststack.ico
WizardSmallImageFile={#SourcePath}\..\faststack\icons\faststack-256.png
WizardStyle=modern dynamic

PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\FastStack
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763

; Ask the user to close FastStack rather than closing it for them: it may have
; unsaved edits. The name is WINDOWS_RUNNING_MUTEX in faststack/identity.py.
AppMutex=FastStackIsRunning
CloseApplications=no

Compression=lzma2/max
SolidCompression=yes
OutputDir={#OutputDir}
OutputBaseFilename=FastStack-windows-x64-setup

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; Files that a newer version no longer has must go: a leftover
; faststack-<old version>.dist-info would make FastStack report the old version.
; Only the program's own library folder is cleared, and only where FastStack is.
Type: filesandordirs; Name: "{app}\_internal"; Check: ReplacesFastStack

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; AppUserModelID is WINDOWS_APP_ID in faststack/identity.py.
Name: "{userprograms}\FastStack"; Filename: "{app}\FastStack.exe"; AppUserModelID: "FastStack.FastStack"
Name: "{userdesktop}\FastStack"; Filename: "{app}\FastStack.exe"; AppUserModelID: "FastStack.FastStack"; Tasks: desktopicon

[Run]
Filename: "{app}\FastStack.exe"; Description: "{cm:LaunchProgram,FastStack}"; Flags: nowait postinstall skipifsilent

[Code]
function ReplacesFastStack: Boolean;
begin
  Result := FileExists(ExpandConstant('{app}\FastStack.exe'))
    and FileExists(ExpandConstant('{app}\_internal\base_library.zip'));
end;

; Per-user installer. App data and downloaded models are deliberately outside
; {app}, so Inno updates and uninstalls preserve them.
#ifndef AppVersion
  #error AppVersion must be passed by build_installer.ps1
#endif

[Setup]
AppId={{7D10A814-6A7D-43D8-A4F4-9D5C1D24A55F}
AppName=Viska
AppVersion={#AppVersion}
AppPublisher=Aeon Media Group AB
DefaultDirName={localappdata}\Programs\Viska
DefaultGroupName=Viska
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\dist\windows
OutputBaseFilename=Viska-{#AppVersion}-windows-x64-setup
Compression=lzma2/max
SolidCompression=yes
SetupIconFile=..\..\build\windows\viska.ico
UninstallDisplayIcon={app}\Viska.exe
UninstallDisplayName=Viska

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; Flags: unchecked

[Files]
Source: "..\..\dist\windows\Viska\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Viska"; Filename: "{app}\Viska.exe"; WorkingDir: "{app}"
Name: "{autoprograms}\Uninstall Viska"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Viska"; Filename: "{app}\Viska.exe"; WorkingDir: "{app}"; Tasks: desktopicon

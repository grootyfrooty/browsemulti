; Inno Setup script: turns dist\BrowseMulti.exe into BrowseMulti-Setup.exe

[Setup]
AppName=BrowseMulti
AppVersion=1.4.0
AppPublisher=BrowseMulti
DefaultDirName={autopf}\BrowseMulti
DefaultGroupName=BrowseMulti
PrivilegesRequired=lowest
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\BrowseMulti.exe
OutputDir=installer_output
OutputBaseFilename=BrowseMulti-Setup
Compression=lzma
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName=BrowseMulti

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "dist\BrowseMulti.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\BrowseMulti"; Filename: "{app}\BrowseMulti.exe"
Name: "{autodesktop}\BrowseMulti"; Filename: "{app}\BrowseMulti.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\BrowseMulti.exe"; Description: "Start BrowseMulti"; Flags: nowait postinstall skipifsilent

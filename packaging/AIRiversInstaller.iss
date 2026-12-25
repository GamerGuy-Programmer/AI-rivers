[Setup]
AppName=AI Rivers
AppVersion=0.2.0
DefaultDirName={autopf}\AI Rivers
DefaultGroupName=AI Rivers
SourceDir=..
OutputDir=dist\installer
OutputBaseFilename=AIRivers-Windows-Setup
PrivilegesRequired=lowest
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64

[Files]
Source: "dist\AIRiversHub\*"; DestDir: "{app}\Hub"; Flags: ignoreversion recursesubdirs
Source: "dist\AIRiversCompanion\*"; DestDir: "{app}\Companion"; Flags: ignoreversion recursesubdirs
Source: "dist\AIRiversAgent\*"; DestDir: "{app}\Agent"; Flags: ignoreversion recursesubdirs
Source: "dist\AIRiversRelay\*"; DestDir: "{app}\Relay"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{group}\AI Rivers"; Filename: "{app}\Hub\AIRiversHub.exe"
Name: "{group}\AI Rivers Companion"; Filename: "{app}\Companion\AIRiversCompanion.exe"
Name: "{group}\Uninstall AI Rivers"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\Hub\AIRiversHub.exe"; Description: "Launch AI Rivers"; Flags: nowait postinstall skipifsilent

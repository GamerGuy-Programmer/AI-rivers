[Setup]
AppName=AI Rivers
AppVersion=0.2.0
DefaultDirName={autopf}\AI Rivers
DefaultGroupName=AI Rivers
OutputDir=dist\installer
OutputBaseFilename=AIRivers-Windows-Setup
PrivilegesRequired=lowest
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64

[Files]
Source: "dist\AIRiversCompanion\AIRiversCompanion.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "dist\AIRiversAgent\AIRiversAgent.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "dist\AIRiversRelay\AIRiversRelay.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\AI Rivers Companion"; Filename: "{app}\AIRiversCompanion.exe"
Name: "{group}\AI Rivers Agent"; Filename: "{app}\AIRiversAgent.exe"
Name: "{group}\Uninstall AI Rivers"; Filename: "{uninstallexe}"

[Run]
Name: "{app}\AIRiversCompanion.exe"; Description: "Launch AI Rivers Companion"; Flags: nowait postinstall skipifsilent

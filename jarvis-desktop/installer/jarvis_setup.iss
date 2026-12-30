; Inno Setup script for J.A.R.V.I.S Desktop
[Setup]
AppName=J.A.R.V.I.S
AppVersion=1.0
AppPublisher=J.A.R.V.I.S
DefaultDirName={autopf}\J.A.R.V.I.S
DefaultGroupName=J.A.R.V.I.S
OutputDir=..\dist
OutputBaseFilename=J.A.R.V.I.S-Setup
SetupIconFile=..\assets\jarvis.ico
UninstallDisplayIcon={app}\J.A.R.V.I.S.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Files]
Source: "..\dist\J.A.R.V.I.S\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\J.A.R.V.I.S"; Filename: "{app}\J.A.R.V.I.S.exe"; IconFilename: "{app}\J.A.R.V.I.S.exe"
Name: "{autodesktop}\J.A.R.V.I.S"; Filename: "{app}\J.A.R.V.I.S.exe"; IconFilename: "{app}\J.A.R.V.I.S.exe"

[Run]
Filename: "{app}\J.A.R.V.I.S.exe"; Description: "Launch J.A.R.V.I.S"; Flags: nowait postinstall skipifsilent

; Inno Setup script for J.A.R.V.I.S Desktop
; Fixed AppId GUID guarantees future updates overwrite in place
; without wiping %APPDATA%\JARVIS\ user data, keys, or login sessions.
[Setup]
AppId={{9F3B2E7A-4D1C-4A8E-B652-1C9D8E7F2A01}
AppName=J.A.R.V.I.S
AppVersion=1.0.3
AppPublisher=Vivek (vicky0420)
DefaultDirName={autopf}\J.A.R.V.I.S
DefaultGroupName=J.A.R.V.I.S
OutputDir=..\dist
OutputBaseFilename=J.A.R.V.I.S-Setup
SetupIconFile=..\assets\jarvis.ico
UninstallDisplayIcon={app}\J.A.R.V.I.S.exe
CloseApplications=yes
RestartApplications=yes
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

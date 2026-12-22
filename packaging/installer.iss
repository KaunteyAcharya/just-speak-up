; Windows installer for JuSpeakUp (Inno Setup 6, free).
; Build after PyInstaller:  iscc /DAppVersion=0.1.0 packaging\installer.iss
; Installs for the current user only: no admin prompt, nothing outside the user's own folders.

#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif

#ifndef BuildDir
  #define BuildDir "..\dist\bin\juspeakup"
#endif

[Setup]
AppId={{6B0F3C1E-7A52-4C7B-9C3E-4A1D5E2B9F10}
AppName=JuSpeakUp
AppVersion={#AppVersion}
AppVerName=JuSpeakUp {#AppVersion}
AppPublisher=Kauntey Acharya
AppPublisherURL=https://github.com/KaunteyAcharya/just-speak-up
AppSupportURL=https://github.com/KaunteyAcharya/just-speak-up/issues
DefaultDirName={localappdata}\Programs\JuSpeakUp
DefaultGroupName=JuSpeakUp
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=JuSpeakUp-Setup
SetupIconFile=juspeakup.ico
UninstallDisplayIcon={app}\JuSpeakUpApp.exe
LicenseFile=..\LICENSE
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=force

[Tasks]
Name: "desktopicon"; Description: "Put Ju on the desktop"; GroupDescription: "Shortcuts:"
Name: "startup"; Description: "Start JuSpeakUp when I sign in to Windows (so Ctrl+Alt dictation always works)"; GroupDescription: "Start:"
Name: "addtopath"; Description: "Let me type 'juspeakup' in a terminal (for power users)"; GroupDescription: "Extras:"; Flags: unchecked

[InstallDelete]
; an update replaces the program files completely, so parts that are no longer needed don't stay behind
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#BuildDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\JuSpeakUp"; Filename: "{app}\JuSpeakUpApp.exe"
Name: "{group}\Uninstall JuSpeakUp"; Filename: "{uninstallexe}"
Name: "{autodesktop}\JuSpeakUp"; Filename: "{app}\JuSpeakUpApp.exe"; Tasks: desktopicon
Name: "{userstartup}\JuSpeakUp"; Filename: "{app}\JuSpeakUpApp.exe"; Parameters: "--no-open"; Tasks: startup

[Registry]
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}"; Tasks: addtopath; Check: NeedsAddPath(ExpandConstant('{app}'))

[Run]
Filename: "{app}\JuSpeakUpApp.exe"; Description: "Start JuSpeakUp now"; Flags: nowait postinstall skipifsilent
; after a one-click update (silent install) start the app again
Filename: "{app}\JuSpeakUpApp.exe"; Flags: nowait; Check: RestartAfterUpdate

[UninstallRun]
Filename: "{cmd}"; Parameters: "/C taskkill /IM JuSpeakUpApp.exe /F"; Flags: runhidden; RunOnceId: "StopApp"

[Messages]
WelcomeLabel2=This installs JuSpeakUp: speech to text that stays on this computer.%n%nThe first time it starts, it downloads the free speech model (about 650 MB) once. After that it works offline.

[Code]
function RestartAfterUpdate: Boolean;
begin
  { only the in-app updater passes /RESTART=1 }
  Result := ExpandConstant('{param:RESTART|0}') = '1';
end;

function NeedsAddPath(Dir: string): Boolean;
var
  Paths: string;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', Paths) then
  begin
    Result := True;
    exit;
  end;
  Result := Pos(';' + Uppercase(Dir) + ';', ';' + Uppercase(Paths) + ';') = 0;
end;

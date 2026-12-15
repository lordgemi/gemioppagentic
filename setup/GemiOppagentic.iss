; NAG-Translate Setup.exe (Inno Setup 6).
; Build:  ISCC.exe setup\GemiOppagentic.iss   ->  setup\Output\NAG-Translate-Setup.exe
;
; The wizard copies the app (~20 MB), then runs install.ps1 in a visible
; window for the big downloads it can't ship inside an .exe: Python packages
; (~1.5 GB), Ollama and the AI models (~16 GB). Uninstall removes the app,
; its Python environment and shortcuts; Ollama and the models are left in
; place (other apps may use them) unless the user ticks the box to remove them.

#define AppName "NAG-Translate"
#define AppVersion "0.2.0"
#define AppPublisher "lordgemi"
#define AppURL "https://github.com/lordgemi/gemioppagentic"

[Setup]
AppId={{6B0F1E2A-8C3D-4E5F-9A7B-1C2D3E4F5A60}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
DefaultDirName={localappdata}\{#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=Output
OutputBaseFilename={#AppName}-Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\assets\nag.ico
SetupIconFile=..\assets\nag.ico
ExtraDiskSpaceRequired=20000000000
InfoBeforeFile=setup_info.txt

[Files]
Source: "..\*.py";                DestDir: "{app}"; Flags: ignoreversion
Source: "..\agentic\*.py";        DestDir: "{app}\agentic"; Flags: ignoreversion
Source: "..\models\*";            DestDir: "{app}\models"; Flags: ignoreversion recursesubdirs
Source: "..\assets\*";            DestDir: "{app}\assets"; Flags: ignoreversion
Source: "..\requirements.txt";    DestDir: "{app}"; Flags: ignoreversion
Source: "..\install.ps1";         DestDir: "{app}"; Flags: ignoreversion
Source: "..\set_shortcut_appid.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\install.bat";         DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md";           DestDir: "{app}"; Flags: ignoreversion
Source: "..\AGENTIC_PLAN.md";     DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\{#AppName}"; Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: """{app}\main.py"""; WorkingDir: "{app}"; IconFilename: "{app}\assets\nag.ico"; AppUserModelID: "lordgemi.NAGTranslate"; Comment: "Agentic live-chat translator"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: """{app}\main.py"""; WorkingDir: "{app}"; IconFilename: "{app}\assets\nag.ico"; AppUserModelID: "lordgemi.NAGTranslate"; Tasks: desktopicon
Name: "{userprograms}\{#AppName} - repair or update"; Filename: "{app}\install.bat"; WorkingDir: "{app}"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Run]
; The real work: Python env, packages, Ollama, speed settings, models.
; -NoShortcut because the shortcuts above are Setup's own (so uninstall removes them).
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\install.ps1"" -InstallDir ""{app}"" -NoShortcut"; WorkingDir: "{app}"; Check: WantDeps; StatusMsg: "Downloading Python packages, Ollama and the AI models (about 18 GB, first install only). A window shows the progress..."; Flags: waituntilterminated
Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: """{app}\main.py"""; WorkingDir: "{app}"; Description: "Start {#AppName} now"; Flags: postinstall nowait skipifsilent unchecked

[UninstallDelete]
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\runtime"
Type: filesandordirs; Name: "{app}\__pycache__"
Type: filesandordirs; Name: "{app}\agentic\__pycache__"
Type: files; Name: "{app}\install.log"

[Code]
// /NODEPS: copy the app only (for testing the wizard; the downloads then
// happen later via the 'repair or update' shortcut).
function WantDeps(): Boolean;
begin
  Result := Pos('/NODEPS', UpperCase(GetCmdTail)) = 0;
end;

var
  RemoveModels: Boolean;

function InitializeUninstall(): Boolean;
begin
  Result := True;
  // Only a person clicking Yes removes the models. Silent uninstalls
  // (/SILENT, /VERYSILENT, /SUPPRESSMSGBOXES) always keep them: plain MsgBox
  // answers YES when suppressed, which is how a silent test once deleted them.
  RemoveModels := False;
  if not UninstallSilent then
    RemoveModels := SuppressibleMsgBox('Also remove the AI models NAG-Translate downloaded (about 16 GB)?' + #13#10 +
      'Choose No if other apps (GemiOppa, GemiTok) use Ollama.',
      mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES;
end;
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Code: Integer;
begin
  if (CurUninstallStep = usUninstall) and RemoveModels then
    Exec(ExpandConstant('{cmd}'), '/c ollama rm qwen3.5:4b hf.co/tencent/Hy-MT3-7B-GGUF:Q4_K_M hy-mt3-fixed:1.8b hf.co/tencent/Hy-MT3-1.8B-GGUF:Q8_0',
         '', SW_HIDE, ewWaitUntilTerminated, Code);
end;




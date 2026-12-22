[Setup]
AppId=LocalWhisper.Desktop.x64
AppName=LocalWhisper
AppVersion=0.9.0-rc.3
VersionInfoVersion=0.9.0.3
AppPublisher=Konstantin-1x
AppPublisherURL=https://github.com/Konstantin-1x/LocalWhisper
DefaultDirName={localappdata}\Programs\LocalWhisper
DefaultGroupName=LocalWhisper
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\release
OutputBaseFilename=LocalWhisper-Setup-x64
SetupIconFile=..\assets\LocalWhisper.ico
UninstallDisplayIcon={app}\LocalWhisper.exe
Compression=zip/1
SolidCompression=no
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
UsePreviousAppDir=yes
[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"
[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked
[Files]
Source: "..\dist\LocalWhisper\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{group}\LocalWhisper"; Filename: "{app}\LocalWhisper.exe"
Name: "{autodesktop}\LocalWhisper"; Filename: "{app}\LocalWhisper.exe"; Tasks: desktopicon
[Run]
Filename: "{app}\LocalWhisper.exe"; Description: "{cm:LaunchProgram,LocalWhisper}"; Flags: nowait postinstall skipifsilent
[Code]
function InitializeSetup(): Boolean;
begin
  Result := True;
  if (not FileExists(ExpandConstant('{sys}\nvcuda.dll'))) and (not WizardSilent) then
    Result := MsgBox('NVIDIA CUDA DLL not found. Transcription requires a compatible NVIDIA driver. Continue with editor and history only?', mbConfirmation, MB_YESNO) = IDYES;
end;

procedure DeleteModel(const Name: String);
var
  Base: String;
begin
  Base := ExpandConstant('{localappdata}\LocalWhisper\models\') + Name + '\';
  DeleteFile(Base+'model.bin');
  DeleteFile(Base+'model.bin.part');
  DeleteFile(Base+'config.json');
  DeleteFile(Base+'preprocessor_config.json');
  DeleteFile(Base+'tokenizer.json');
  DeleteFile(Base+'vocabulary.txt');
  DeleteFile(Base+'vocabulary.json');
  RemoveDir(Base);
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
var
  Base: String;
begin
  if (Step <> usPostUninstall) or UninstallSilent then Exit;
  Base := ExpandConstant('{localappdata}\LocalWhisper\');
  if MsgBox('Удалить модели из стандартной папки LocalWhisper? Другие каталоги сохранятся.' + #13#10 + 'Remove models in the default folder only?', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then begin
    DeleteModel('tiny'); DeleteModel('base'); DeleteModel('small'); DeleteModel('medium');
    DeleteModel('large-v3'); DeleteModel('large-v3-turbo');
    DeleteFile(Base+'models\silero\silero_vad_v6.onnx');
    DeleteFile(Base+'models\speaker\model.onnx');
    DeleteFile(Base+'models\speaker\nemo_en_titanet_small.onnx');
  end;
  if MsgBox('Удалить историю расшифровок? / Delete transcription history?', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then begin
    DeleteFile(Base+'database\history.sqlite3');
    DeleteFile(Base+'database\history.sqlite3-wal');
    DeleteFile(Base+'database\history.sqlite3-shm');
  end;
  if MsgBox('Удалить настройки? / Delete application settings?', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then begin
    DeleteFile(Base+'settings\ui.ini');
    DeleteFile(Base+'settings\models.txt');
  end;
end;

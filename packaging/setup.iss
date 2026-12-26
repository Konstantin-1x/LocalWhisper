[Setup]
AppId=LocalWhisper.Desktop.x64
AppName=LocalWhisper
AppVersion=0.9.0-rc.4
VersionInfoVersion=0.9.0.4
AppPublisher=Konstantin-1x
AppPublisherURL=https://github.com/Konstantin-1x/LocalWhisper
DefaultDirName={localappdata}\Programs\LocalWhisper
DefaultGroupName=LocalWhisper
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\release\online
OutputBaseFilename=LocalWhisper-Online-Setup-x64
SetupIconFile=..\assets\LocalWhisper.ico
UninstallDisplayIcon={app}\LocalWhisper.exe
ArchiveExtraction=auto
Compression=lzma2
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
Name: cuda; Description: "NVIDIA CUDA / cuDNN (GPU, ~1.33 GB)"
Name: tiny; Description: "tiny (78 MB)"; Flags: unchecked
Name: base; Description: "base (148 MB)"; Flags: unchecked
Name: small; Description: "small (486 MB)"; Flags: unchecked
Name: medium; Description: "medium (1.53 GB)"; Flags: unchecked
Name: large; Description: "large-v3 (3.09 GB)"; Flags: unchecked
Name: turbo; Description: "large-v3-turbo (1.62 GB)"; Flags: unchecked
Name: speaker; Description: "Speaker diarization (47 MB)"; Flags: unchecked
[Files]
#include "..\build\payloads.iss"
[Icons]
Name: "{group}\LocalWhisper"; Filename: "{app}\LocalWhisper.exe"
Name: "{autodesktop}\LocalWhisper"; Filename: "{app}\LocalWhisper.exe"; Tasks: desktopicon
[Run]
Filename: "{app}\LocalWhisper.exe"; Parameters: "--install-models {code:SelectedModels}"; Check: HasModels; StatusMsg: "LocalWhisper: models"; Flags: waituntilterminated
Filename: "{app}\LocalWhisper.exe"; Description: "{cm:LaunchProgram,LocalWhisper}"; Flags: nowait postinstall skipifsilent
[Code]
var
  CheckedDir: String;
  DownloadCuda: Boolean;

#include "..\build\runtime.iss"

function ShouldDownloadCuda: Boolean;
var
  Dir: String;
begin
  Dir := ExpandConstant('{app}');
  if CheckedDir <> Dir then begin
    DownloadCuda := NeedCuda();
    CheckedDir := Dir;
  end;
  Result := DownloadCuda;
end;

function SelectedModels(Param: String): String;
begin
  Result := '';
  if WizardIsTaskSelected('tiny') then Result := Result + ' tiny';
  if WizardIsTaskSelected('base') then Result := Result + ' base';
  if WizardIsTaskSelected('small') then Result := Result + ' small';
  if WizardIsTaskSelected('medium') then Result := Result + ' medium';
  if WizardIsTaskSelected('large') then Result := Result + ' large-v3';
  if WizardIsTaskSelected('turbo') then Result := Result + ' large-v3-turbo';
  if WizardIsTaskSelected('speaker') then Result := Result + ' speaker';
end;

function HasModels: Boolean;
begin
  Result := SelectedModels('') <> '';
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
    if MsgBox('Удалить ежедневные резервные копии истории? / Remove daily history backups?', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(Base+'database\backups\history-????-??-??.sqlite3', False, True, False);
  end;
  if MsgBox('Удалить настройки? / Delete application settings?', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then begin
    DeleteFile(Base+'settings\ui.ini');
    DeleteFile(Base+'settings\models.txt');
  end;
end;

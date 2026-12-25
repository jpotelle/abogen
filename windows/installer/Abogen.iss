#include "revision.iss"
#define Launcher "{app}\app\windows\launcher\launcher.py"
#define PythonW "{app}\venv\Scripts\pythonw.exe"
#define Icon "{app}\app\abogen\assets\icon.ico"

[Setup]
AppId=KT.Abogen
AppName=Abogen
AppVersion=kt-dev {#ShortRevision}
AppPublisher=KT
AppPublisherURL=https://github.com/jpotelle/abogen
DefaultDirName={localappdata}\Programs\Abogen
DisableDirPage=no
DisableProgramGroupPage=yes
DefaultGroupName=Abogen
PrivilegesRequired=lowest
SetupArchitecture=x64
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.22000
ArchiveExtraction=full
OutputDir=.
OutputBaseFilename=Abogen-Setup
SetupIconFile=icon.ico
UninstallDisplayIcon={#Icon}
WizardStyle=modern
Compression=zip
AppMutex=Local\KT.Abogen.abogen,Local\KT.Abogen.review
SetupMutex=Local\KT.Abogen.Setup
CloseApplications=no
RestartApplications=no
UsePreviousAppDir=yes
ShowLanguageDialog=no

[Files]
Source: "python.zip"; Flags: dontcopy nocompression
Source: "uv.zip"; Flags: dontcopy nocompression
Source: "source.zip"; Flags: dontcopy nocompression
Source: "provision.py"; Flags: dontcopy
Source: "LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Registry]
Root: HKCU; Subkey: "Software\Abogen"; ValueType: string; ValueName: "Manifest"; ValueData: "{app}\installation.json"; Flags: uninsdeletevalue uninsdeletekeyifempty
Root: HKCU; Subkey: "Software\Abogen"; ValueType: string; ValueName: "InstallDir"; ValueData: "{app}"; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Abogen"; ValueType: string; ValueName: "Commit"; ValueData: "{#Revision}"; Flags: uninsdeletevalue

[Icons]
Name: "{group}\Start Abogen"; Filename: "{#PythonW}"; Parameters: "-I -X utf8 ""{#Launcher}"" start abogen"; WorkingDir: "{app}"; IconFilename: "{#Icon}"
Name: "{group}\Stop Abogen"; Filename: "{#PythonW}"; Parameters: "-I -X utf8 ""{#Launcher}"" stop abogen"; WorkingDir: "{app}"; IconFilename: "{sys}\imageres.dll"; IconIndex: 94
Name: "{group}\Start ChapterReview"; Filename: "{#PythonW}"; Parameters: "-I -X utf8 ""{#Launcher}"" start review"; WorkingDir: "{app}"; IconFilename: "{#Icon}"
Name: "{group}\Stop ChapterReview"; Filename: "{#PythonW}"; Parameters: "-I -X utf8 ""{#Launcher}"" stop review"; WorkingDir: "{app}"; IconFilename: "{sys}\imageres.dll"; IconIndex: 94
Name: "{userdesktop}\Start Abogen"; Filename: "{#PythonW}"; Parameters: "-I -X utf8 ""{#Launcher}"" start abogen"; WorkingDir: "{app}"; IconFilename: "{#Icon}"
Name: "{userdesktop}\Stop Abogen"; Filename: "{#PythonW}"; Parameters: "-I -X utf8 ""{#Launcher}"" stop abogen"; WorkingDir: "{app}"; IconFilename: "{sys}\imageres.dll"; IconIndex: 94
Name: "{userdesktop}\Start ChapterReview"; Filename: "{#PythonW}"; Parameters: "-I -X utf8 ""{#Launcher}"" start review"; WorkingDir: "{app}"; IconFilename: "{#Icon}"
Name: "{userdesktop}\Stop ChapterReview"; Filename: "{#PythonW}"; Parameters: "-I -X utf8 ""{#Launcher}"" stop review"; WorkingDir: "{app}"; IconFilename: "{sys}\imageres.dll"; IconIndex: 94

[UninstallDelete]
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\tools"
Type: filesandordirs; Name: "{app}\venv"
Type: files; Name: "{app}\installation.json"

[Code]
const
  RuntimeSha = 'cc0ff0eb1dc3f5188ae6300faef32bf5beeba4bdd6e8e445a9184072096b713b';
  RuntimeUrl = 'https://download.visualstudio.microsoft.com/download/pr/ced55bd0-7b56-4221-832d-ba87f2f40e8c/CC0FF0EB1DC3F5188AE6300FAEF32BF5BEEBA4BDD6E8E445A9184072096B713B/VC_redist.x64.exe';
var
  Paths: TInputDirWizardPage;
  Progress: TOutputMarqueeProgressWizardPage;
  Activity: TNewMemo;
  Existing, LogFile, Stage, LastLine: String;

procedure RecordLine(const S: String; const Error, FirstLine: Boolean);
begin
  if Trim(S) <> '' then LastLine := Copy(Trim(S), 1, 350);
  SaveStringToFile(LogFile, UTF8Encode(S + #13#10), True);
  if WizardSilent or (Trim(S) = '') then Exit;
  if (Copy(S, 1, 2) = '[P') or (Copy(S, 1, 2) = '[V') then
    if Copy(S, 5, 2) = '] ' then Progress.SetText(S, 'Log file: ' + LogFile);
  { Bound the live view while preserving every line in setup.log. }
  while Activity.Lines.Count >= 120 do Activity.Lines.Delete(0);
  Activity.Lines.Add(Copy(S, 1, 500));
  Activity.SelStart := Length(Activity.Text);
  SendMessage(Activity.Handle, $00B7, 0, 0); { EM_SCROLLCARET }
  Progress.Animate;
end;

procedure Step(const ID, MessageText: String);
begin
  Stage := '[' + ID + '] ' + MessageText;
  Progress.SetText(MessageText, 'Log file: ' + LogFile);
  RecordLine(Stage, False, False);
  LastLine := '';
end;

procedure InitializeWizard;
var
  ActivityTop: Integer;
begin
  RegQueryStringValue(HKCU, 'Software\Abogen', 'InstallDir', Existing);
  Paths := CreateInputDirPage(wpSelectDir, 'Storage folders', 'Choose separate folders for models and finished books.',
    'Setup installs Python 3.12 and downloads speech components. Setup prefers NVIDIA CUDA acceleration and can use the CPU. Your old installation is left alone.', False, '');
  Paths.Add('Cache and models');
  Paths.Add('Finished audiobooks');
  Paths.Values[0] := GetPreviousData('Cache', ExpandConstant('{localappdata}\Abogen\cache'));
  Paths.Values[1] := GetPreviousData('Output', ExpandConstant('{localappdata}\Abogen\output'));
  Progress := CreateOutputMarqueeProgressPage('Installing Abogen and ChapterReview', 'Setup activity appears below. Large downloads may take several minutes.');
  Activity := TNewMemo.Create(Progress);
  Activity.Parent := Progress.Surface;
  ActivityTop := Progress.ProgressBar.Top + Progress.ProgressBar.Height + ScaleY(10);
  if ActivityTop < Progress.Msg2Label.Top + Progress.Msg2Label.Height + ScaleY(10) then
    ActivityTop := Progress.Msg2Label.Top + Progress.Msg2Label.Height + ScaleY(10);
  Activity.SetBounds(0, ActivityTop, Progress.SurfaceWidth, Progress.SurfaceHeight - ActivityTop);
  Activity.Anchors := [akLeft, akTop, akRight, akBottom];
  Activity.ReadOnly := True;
  Activity.ScrollBars := ssVertical;
  Activity.WordWrap := True;
end;

procedure RegisterPreviousData(PreviousDataKey: Integer);
begin
  SetPreviousData(PreviousDataKey, 'Cache', Paths.Values[0]);
  SetPreviousData(PreviousDataKey, 'Output', Paths.Values[1]);
end;

function Quote(S: String): String;
begin
  Result := '"' + S + '"';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Temp, Uv, Python, Params, Problem: String;
  Code: Integer;
  Details: AnsiString;
begin
  Result := '';
  Temp := ExpandConstant('{tmp}\');
  LogFile := ExpandConstant('{localappdata}\Abogen\logs\setup.log');
  if not ForceDirectories(ExtractFileDir(LogFile)) or
     not SaveStringToFile(LogFile, 'Abogen Setup {#Revision}' + #13#10, False) then begin
    Result := '[S01] Cannot write the setup log. Check folder permissions for ' + LogFile;
    Exit;
  end;
  Activity.Clear;
  Progress.Show;
  try
    try
      Step('S02', 'Checking the Microsoft Visual C++ x64 runtime');
      if not FileExists(ExpandConstant('{sys}\msvcp140.dll')) or
         not FileExists(ExpandConstant('{sys}\vcruntime140_1.dll')) then begin
        Step('S03', 'Downloading and verifying the Microsoft Visual C++ x64 runtime');
        DownloadTemporaryFile(RuntimeUrl, 'VC_redist.x64.exe', RuntimeSha, nil);
        Step('S04', 'Installing the Microsoft Visual C++ x64 runtime');
        if not ShellExec('open', Temp + 'VC_redist.x64.exe', '/install /passive /norestart', '', SW_SHOW, ewWaitUntilTerminated, Code) then
          RaiseException('Cannot start Microsoft Setup. ' + SysErrorMessage(Code));
        if Code = 3010 then begin
          NeedsRestart := True;
          RaiseException('Restart Windows and run Setup again.');
        end;
        if (Code <> 0) and (Code <> 1638) then
          RaiseException('Microsoft Visual C++ runtime setup returned ' + IntToStr(Code));
      end;
      if not FileExists(ExpandConstant('{sys}\msvcp140.dll')) or
         not FileExists(ExpandConstant('{sys}\vcruntime140_1.dll')) then
        RaiseException('Microsoft Visual C++ runtime verification failed. Restart Windows and retry.');
      Step('S05', 'Unpacking bundled 64-bit Python 3.12');
      Python := Temp + 'python\python.exe';
      if not FileExists(Temp + 'python.zip') then ExtractTemporaryFile('python.zip');
      ExtractArchive(Temp + 'python.zip', ExpandConstant('{tmp}'), '', True, nil);
      if not FileExists(Python) then RaiseException('Missing ' + Python);
      Step('S06', 'Unpacking the bundled uv package manager');
      Uv := Temp + 'uv.exe';
      if not FileExists(Temp + 'uv.zip') then ExtractTemporaryFile('uv.zip');
      ExtractArchive(Temp + 'uv.zip', ExpandConstant('{tmp}'), '', False, nil);
      if not FileExists(Uv) then RaiseException('Missing ' + Uv);
      Step('S07', 'Extracting the application archive and setup script');
      if not FileExists(Temp + 'source.zip') then ExtractTemporaryFile('source.zip');
      if not FileExists(Temp + 'provision.py') then ExtractTemporaryFile('provision.py');
      DeleteFile(Temp + 'error.txt');
      Params := '-I -u -X utf8 ' + Quote(Temp + 'provision.py') + ' ' +
        Quote(WizardDirValue) + ' ' + Quote(Paths.Values[0]) + ' ' +
        Quote(Paths.Values[1]) + ' {#Revision} {#SourceHash} ' +
        Quote(Existing) + ' ' + Quote(Uv);
      Step('S08', 'Starting Python to check HTTP ports and install dependencies');
      if not ExecAndLogOutput(Python, Params, ExpandConstant('{tmp}'), SW_HIDE,
                             ewWaitUntilTerminated, Code, @RecordLine) then
        RaiseException('Windows could not start ' + Python + ' (error ' +
                       IntToStr(Code) + '). ' + SysErrorMessage(Code));
      if Code <> 0 then begin
        if LoadStringFromFile(Temp + 'error.txt', Details) then begin
          Stage := '';
          Problem := UTF8Decode(Details);
        end else begin
          Problem := 'Bundled Python exited with code ' + IntToStr(Code) + '.';
          if LastLine <> '' then Problem := Problem + #13#10 + LastLine;
        end;
        RaiseException(Problem);
      end;
      RecordLine('Application verification complete.', False, False);
    except
      Result := GetExceptionMessage;
      if Stage <> '' then Result := Stage + #13#10 + Result;
      RecordLine(Result, True, False);
      Result := Result + #13#10 + 'Log file: ' + LogFile;
    end;
  finally
    Progress.Hide;
  end;
end;

procedure OfferRemoval(GroupName, Description: String);
var
  Code: Integer;
begin
  if MsgBox('Also remove ' + Description + '?', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then begin
    if not Exec(ExpandConstant('{#PythonW}'), '-I -X utf8 "' + ExpandConstant('{#Launcher}') +
       '" cleanup ' + GroupName, ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, Code)
       or (Code <> 0) then
      MsgBox('Some data could not be removed. Your output folder will be preserved.', mbInformation, MB_OK);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usUninstall) and not UninstallSilent then begin
    OfferRemoval('settings', 'settings and pronunciation overrides');
    OfferRemoval('reviews', 'all saved ChapterReview reviews, including previous reviews in the same folder');
    OfferRemoval('cache', 'private model and package caches');
  end;
end;

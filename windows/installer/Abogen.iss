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
DefaultDirName={autopf}\Abogen
DisableDirPage=yes
DisableProgramGroupPage=yes
DefaultGroupName=Abogen
PrivilegesRequired=admin
RedirectionGuard=yes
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
SetupMutex=Global\KT.Abogen.Setup
CloseApplications=no
RestartApplications=no
UsePreviousAppDir=no
ShowLanguageDialog=no

[Files]
Source: "python.zip"; Flags: dontcopy nocompression
Source: "uv.zip"; Flags: dontcopy nocompression
Source: "source.zip"; Flags: dontcopy nocompression
Source: "provision.py"; Flags: dontcopy
Source: "LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Registry]
Root: HKLM; Subkey: "Software\Abogen"; ValueType: string; ValueName: "Manifest"; ValueData: "{app}\installation.json"; Flags: uninsdeletevalue uninsdeletekeyifempty
Root: HKLM; Subkey: "Software\Abogen"; ValueType: string; ValueName: "InstallDir"; ValueData: "{app}"; Flags: uninsdeletevalue
Root: HKLM; Subkey: "Software\Abogen"; ValueType: string; ValueName: "Commit"; ValueData: "{#Revision}"; Flags: uninsdeletevalue

[Icons]
Name: "{group}\Start Abogen"; Filename: "{#PythonW}"; Parameters: "-I -X utf8 ""{#Launcher}"" start abogen"; WorkingDir: "{app}"; IconFilename: "{#Icon}"
Name: "{group}\Stop Abogen"; Filename: "{#PythonW}"; Parameters: "-I -X utf8 ""{#Launcher}"" stop abogen"; WorkingDir: "{app}"; IconFilename: "{sys}\imageres.dll"; IconIndex: 94
Name: "{group}\Start ChapterReview"; Filename: "{#PythonW}"; Parameters: "-I -X utf8 ""{#Launcher}"" start review"; WorkingDir: "{app}"; IconFilename: "{#Icon}"
Name: "{group}\Stop ChapterReview"; Filename: "{#PythonW}"; Parameters: "-I -X utf8 ""{#Launcher}"" stop review"; WorkingDir: "{app}"; IconFilename: "{sys}\imageres.dll"; IconIndex: 94
Name: "{commondesktop}\Start Abogen"; Filename: "{#PythonW}"; Parameters: "-I -X utf8 ""{#Launcher}"" start abogen"; WorkingDir: "{app}"; IconFilename: "{#Icon}"
Name: "{commondesktop}\Stop Abogen"; Filename: "{#PythonW}"; Parameters: "-I -X utf8 ""{#Launcher}"" stop abogen"; WorkingDir: "{app}"; IconFilename: "{sys}\imageres.dll"; IconIndex: 94
Name: "{commondesktop}\Start ChapterReview"; Filename: "{#PythonW}"; Parameters: "-I -X utf8 ""{#Launcher}"" start review"; WorkingDir: "{app}"; IconFilename: "{#Icon}"
Name: "{commondesktop}\Stop ChapterReview"; Filename: "{#PythonW}"; Parameters: "-I -X utf8 ""{#Launcher}"" stop review"; WorkingDir: "{app}"; IconFilename: "{sys}\imageres.dll"; IconIndex: 94

Name: "{group}\Abogen storage folders"; Filename: "{#PythonW}"; Parameters: "-I -X utf8 ""{#Launcher}"" folders abogen"; WorkingDir: "{app}"; IconFilename: "{#Icon}"

[UninstallDelete]
Type: files; Name: "{app}\logs\setup.log"
Type: dirifempty; Name: "{app}\logs"
Type: filesandordirs; Name: "{commonappdata}\Abogen\models\Kokoro-82M"
Type: dirifempty; Name: "{commonappdata}\Abogen\models"
Type: dirifempty; Name: "{commonappdata}\Abogen"
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\tools"
Type: filesandordirs; Name: "{app}\venv"
Type: files; Name: "{app}\installation.json"

[Code]
const
  RuntimeSha = 'cc0ff0eb1dc3f5188ae6300faef32bf5beeba4bdd6e8e445a9184072096b713b';
  RuntimeUrl = 'https://download.visualstudio.microsoft.com/download/pr/ced55bd0-7b56-4221-832d-ba87f2f40e8c/CC0FF0EB1DC3F5188AE6300FAEF32BF5BEEBA4BDD6E8E445A9184072096B713B/VC_redist.x64.exe';
var
  Maintenance: TInputOptionWizardPage;
  Progress: TOutputMarqueeProgressWizardPage;
  Activity: TNewMemo;
  Existing, LogFile, Stage, LastLine: String;

{ AppMutex reports the package name even when only ChapterReview is open.
  Check the same machine-wide mutexes separately for setup and removal. }
function RunningServers: String;
begin
  Result := '';
  if CheckForMutexes('Global\KT.Abogen.abogen') then
    Result := '[S09] Abogen is running. Use the Stop Abogen shortcut.';
  if CheckForMutexes('Global\KT.Abogen.review') then begin
    if Result <> '' then Result := Result + #13#10;
    Result := Result + '[S10] ChapterReview is running. Save your review and use the Stop ChapterReview shortcut.';
  end;
end;

function WaitForServersToStop: Boolean;
var
  Problem: String;
begin
  Result := False;
  Problem := RunningServers;
  while Problem <> '' do begin
    Log(Problem);
    if SuppressibleMsgBox(Problem + #13#10#13#10 +
        'Closing the browser does not stop a server. Click Retry when ready.',
        mbError, MB_RETRYCANCEL, IDCANCEL) <> IDRETRY then Exit;
    Problem := RunningServers;
  end;
  Result := True;
end;

function InitializeSetup: Boolean;
begin
  Result := WaitForServersToStop;
end;

function InitializeUninstall: Boolean;
begin
  Result := WaitForServersToStop;
end;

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
  RegQueryStringValue(HKLM, 'Software\Abogen', 'InstallDir', Existing);
  if Existing <> '' then begin
    Maintenance := CreateInputOptionPage(wpWelcome, 'Update or repair Abogen',
      'These options apply to Abogen and ChapterReview for all users.',
      'Both options keep your books, settings and reviews. Close both applications before continuing.',
      True, False);
    Maintenance.Add('&Update - keep working components and install only needed changes');
    Maintenance.Add('&Repair - rebuild the Python environment and verify shared files');
    Maintenance.SelectedValueIndex := 0;
  end;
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

function Quote(S: String): String;
begin
  Result := '"' + S + '"';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Temp, Uv, Python, Params, Problem, Mode: String;
  Code: Integer;
  Details: AnsiString;
begin
  { A server may have started while the maintenance page was open. }
  Result := RunningServers;
  if Result <> '' then Exit;
  Mode := 'fresh';
  if Existing <> '' then begin
    Mode := 'update';
    if Maintenance.SelectedValueIndex = 1 then Mode := 'repair';
  end;
  Temp := ExpandConstant('{tmp}\');
  if CompareText(WizardDirValue, ExpandConstant('{autopf}\Abogen')) <> 0 then begin
    Result := '[S00] Machine installation requires ' + ExpandConstant('{autopf}\Abogen');
    Exit;
  end;
  LogFile := ExpandConstant('{autopf}\Abogen\logs\setup.log');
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
        Quote(WizardDirValue) + ' ' + Quote(ExpandConstant('{commonappdata}')) +
        ' {#Revision} {#SourceHash} ' +
        Quote(Existing) + ' ' + Quote(Uv) + ' ' + Mode;
      Step('S08', 'Checking HTTP ports and dependencies (' + Mode + ')');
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

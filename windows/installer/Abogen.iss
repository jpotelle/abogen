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
Source: "source.zip"; Flags: dontcopy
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
  UvUrl = 'https://github.com/astral-sh/uv/releases/download/0.13.15/uv-x86_64-pc-windows-msvc.zip';
  UvSha = 'acd56d3aa1f34368c52f7f5d3230abdf3e17f43247c396c0096821f5219b5c6c';
  RuntimeSha = 'cc0ff0eb1dc3f5188ae6300faef32bf5beeba4bdd6e8e445a9184072096b713b';
  RuntimeUrl = 'https://download.visualstudio.microsoft.com/download/pr/ced55bd0-7b56-4221-832d-ba87f2f40e8c/CC0FF0EB1DC3F5188AE6300FAEF32BF5BEEBA4BDD6E8E445A9184072096B713B/VC_redist.x64.exe';
var
  Paths: TInputDirWizardPage;
  Progress: TOutputMarqueeProgressWizardPage;
  Existing: String;

function SetEnv(Name, Value: String): Boolean;
  external 'SetEnvironmentVariableW@kernel32.dll stdcall';

procedure InitializeWizard;
begin
  RegQueryStringValue(HKCU, 'Software\Abogen', 'InstallDir', Existing);
  Paths := CreateInputDirPage(wpSelectDir, 'Storage folders', 'Choose separate folders for models and finished books.',
    'Setup installs Python 3.12 and downloads speech components. Setup prefers NVIDIA CUDA acceleration and can use the CPU. Your old installation is left alone.', False, '');
  Paths.Add('Cache and models');
  Paths.Add('Finished audiobooks');
  Paths.Values[0] := GetPreviousData('Cache', ExpandConstant('{localappdata}\Abogen\cache'));
  Paths.Values[1] := GetPreviousData('Output', ExpandConstant('{localappdata}\Abogen\output'));
  Progress := CreateOutputMarqueeProgressPage('Installing Abogen and ChapterReview', 'This may take several minutes.');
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
  Temp, Uv, Params, LogFile, Problem: String;
  Code: Integer;
  Details: AnsiString;
begin
  Result := '';
  Temp := ExpandConstant('{tmp}\');
  LogFile := ExpandConstant('{localappdata}\Abogen\logs\setup.log');
  Progress.Show;
  try
    try
      if not FileExists(ExpandConstant('{sys}\msvcp140.dll')) or
         not FileExists(ExpandConstant('{sys}\vcruntime140_1.dll')) then begin
        Progress.SetText('Downloading the Microsoft Visual C++ runtime...', '');
        DownloadTemporaryFile(RuntimeUrl, 'VC_redist.x64.exe', RuntimeSha, nil);
        if not ShellExec('open', Temp + 'VC_redist.x64.exe', '/install /passive /norestart', '', SW_SHOW, ewWaitUntilTerminated, Code) then
          RaiseException('Cannot start the Microsoft Visual C++ runtime installer.');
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
      Progress.SetText('Obtaining a verified private copy of uv...', '');
      Uv := Temp + 'uv.exe';
      if not FileExists(Uv) then begin
        DownloadTemporaryFile(UvUrl, 'uv.zip', UvSha, nil);
        ExtractArchive(Temp + 'uv.zip', ExpandConstant('{tmp}'), '', False, nil);
      end;
      if not FileExists(Uv) then RaiseException('uv.exe was missing from the download.');
      if not FileExists(Temp + 'source.zip') then ExtractTemporaryFile('source.zip');
      if not FileExists(Temp + 'provision.py') then ExtractTemporaryFile('provision.py');
      DeleteFile(Temp + 'error.txt');
      DeleteFile(Temp + 'provision.log');
      if not SetEnv('UV_PYTHON_INSTALL_DIR', Temp + 'python') then RaiseException('Cannot configure Python.');
      SetEnv('VIRTUAL_ENV', '');
      SetEnv('UV_PROJECT_ENVIRONMENT', '');
      SetEnv('UV_CACHE_DIR', Temp + 'bootstrap');
      SetEnv('UV_PYTHON_DOWNLOADS', 'automatic');
      SetEnv('UV_HTTP_TIMEOUT', '180');
      Params := '--no-config run --no-project --managed-python --python 3.12 -- python -I -X utf8 ' +
        Quote(Temp + 'provision.py') + ' ' + Quote(WizardDirValue) + ' ' +
        Quote(Paths.Values[0]) + ' ' + Quote(Paths.Values[1]) + ' {#Revision} {#SourceHash} ' +
        Quote(Existing) + ' ' + Quote(Uv);
      Progress.SetText('Installing Python, PyTorch, Kokoro, spaCy and checking both applications...',
        'For detailed progress see ' + Temp + 'provision.log');
      if not Exec(Uv, Params, ExpandConstant('{tmp}'), SW_HIDE, ewWaitUntilTerminated, Code) then
        RaiseException('Unable to run the downloaded uv executable.');
      ForceDirectories(ExtractFileDir(LogFile));
      if FileExists(Temp + 'provision.log') then FileCopy(Temp + 'provision.log', LogFile, False);
      if Code <> 0 then begin
        Problem := 'Python 3.12 could not start. Check access to Python downloads at releases.astral.sh and GitHub.';
        if LoadStringFromFile(Temp + 'error.txt', Details) then
          Problem := UTF8Decode(Details) + #13#10 + 'See ' + LogFile;
        RaiseException(Problem);
      end;
    except
      Result := GetExceptionMessage;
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

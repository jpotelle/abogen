#Requires -Version 7.0
[CmdletBinding()]
param([string] $Compiler)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
if (-not $IsWindows) { throw 'Build this installer on Windows with PowerShell 7.' }
if (-not (Get-Command git.exe -ErrorAction SilentlyContinue)) { throw 'Git for Windows is required to build.' }
if (-not $Compiler) {
    $Compiler = @(
        (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source
        "$env:ProgramFiles\Inno Setup 7\ISCC.exe"
        "${env:ProgramFiles(x86)}\Inno Setup 7\ISCC.exe"
        "$env:LOCALAPPDATA\Programs\Inno Setup 7\ISCC.exe"
    ) | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } | Select-Object -First 1
}
if (-not $Compiler) { throw 'Install Inno Setup 7 or supply its ISCC.exe with -Compiler.' }
$Revision = git.exe -C $Root rev-parse --verify HEAD
if ($LASTEXITCODE -or $Revision -notmatch '^[a-f0-9]{40}$') { throw 'Cannot identify Git revision.' }
$Changes = git.exe -C $Root status --porcelain -- abogen plugins tools/ChapterReview.py windows LICENSE README.md pyproject.toml
if ($LASTEXITCODE -or $Changes) { throw 'Commit your application and packaging changes before building.' }
$Stage = Join-Path $Root "dist\build-$([guid]::NewGuid())"
$Target = Join-Path $Root 'dist\Abogen-Setup.exe'
New-Item -ItemType Directory -Path $Stage -Force | Out-Null
try {
    $Source = Join-Path $Stage 'source.zip'
    git.exe -C $Root archive --format=zip "--output=$Source" $Revision -- abogen plugins tools/ChapterReview.py windows/launcher pyproject.toml LICENSE README.md
    if ($LASTEXITCODE) { throw 'Cannot archive the source.' }
    $Digest = (Get-FileHash -LiteralPath $Source -Algorithm SHA256).Hash
    Copy-Item -Path "$PSScriptRoot\installer\Abogen.iss","$PSScriptRoot\installer\provision.py","$Root\LICENSE","$Root\abogen\assets\icon.ico" -Destination $Stage
    @"
#define Revision "$Revision"
#define ShortRevision "$($Revision.Substring(0,8))"
#define SourceHash "$Digest"
"@ | Set-Content -LiteralPath "$Stage\revision.iss" -Encoding ascii
    & $Compiler "$Stage\Abogen.iss"
    if ($LASTEXITCODE) { throw 'Inno Setup compilation failed.' }
    Move-Item -LiteralPath "$Stage\Abogen-Setup.exe" -Destination $Target -Force
    Get-FileHash -LiteralPath $Target -Algorithm SHA256
} finally {
    Remove-Item -LiteralPath $Stage -Recurse -Force
}

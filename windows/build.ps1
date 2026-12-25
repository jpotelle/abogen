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
function Get-VerifiedArchive([string]$Uri, [string]$Digest, [string]$Path) {
    $Saved = Join-Path $BuildCache $Digest
    if ((Test-Path -LiteralPath $Saved -PathType Leaf) -and
        (Get-FileHash -LiteralPath $Saved -Algorithm SHA256).Hash -eq $Digest) {
        Write-Host "Reusing verified $(Split-Path -Leaf $Path)"
        Copy-Item -LiteralPath $Saved -Destination $Path
        return
    }
    Invoke-WebRequest -Uri $Uri -OutFile $Path -MaximumRetryCount 3
    if ((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -ne $Digest) {
        throw "Archive verification failed for $Uri"
    }
    Copy-Item -LiteralPath $Path -Destination $Saved -Force
}

$BuildCache = Join-Path $Root 'dist\downloads'
$Stage = Join-Path $Root "dist\build-$([guid]::NewGuid())"
$Target = Join-Path $Root 'dist\Abogen-Setup.exe'
New-Item -ItemType Directory -Path $Stage, $BuildCache -Force | Out-Null
try {
    # The build PC downloads and verifies the bootstrap runtime. Setup can
    # now start Python even when the Python release host is unavailable.
    Get-VerifiedArchive 'https://github.com/astral-sh/uv/releases/download/0.13.15/uv-x86_64-pc-windows-msvc.zip' 'acd56d3aa1f34368c52f7f5d3230abdf3e17f43247c396c0096821f5219b5c6c' "$Stage\uv.zip"
    Get-VerifiedArchive 'https://releases.astral.sh/github/python-build-standalone/releases/download/20261211/cpython-3.12.16%2B20261211-x86_64-pc-windows-msvc-install_only_stripped.tar.gz' '7e10570ab4d0c7b21560f86ddf8b2214f4192a9ec4428c57b8250adab68755cd' "$Stage\python.tar.gz"
    $Runtime = Join-Path $Stage 'runtime'
    New-Item -ItemType Directory -Path $Runtime | Out-Null
    & "$env:SystemRoot\System32\tar.exe" -xf "$Stage\python.tar.gz" -C $Runtime
    if ($LASTEXITCODE) { throw 'Failed to extract standalone Python.' }
    foreach ($File in 'python.exe', 'pythonw.exe', 'python312.dll', 'DLLs\_tkinter.pyd', 'LICENSE.txt') {
        if (-not (Test-Path -LiteralPath "$Runtime\python\$File")) { throw "Missing Python file $File" }
    }
    [IO.Compression.ZipFile]::CreateFromDirectory($Runtime, "$Stage\python.zip", [IO.Compression.CompressionLevel]::Fastest, $false)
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

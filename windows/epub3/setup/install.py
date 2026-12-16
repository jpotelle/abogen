"""Install a verified Abogen snapshot into a private Windows user directory."""

import hashlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import traceback
from zipfile import ZipFile

SOURCE = Path(__file__).resolve().parent
sys.path.insert(0, str(SOURCE))
from launcher import exclusive, URL

COMMIT = "c1e7c92b58ee715d8974663797337377742353d8"
DIGEST = "4818fbc345e5e1236e0e13c777671852e5c0440518c052b881d6c2e35e7d951c"
ARCHIVE = SOURCE / "source.zip"
ENGLISH = "https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl"
REQUIREMENTS = [
    "torch==2.11.0+cu128",
    "kokoro==0.9.4",
    "misaki==0.9.4",
    "transformers==4.57.6",
    ENGLISH,
]

SHORTCUTS = r"""
$ErrorActionPreference = 'Stop'
#Requires -Version 7.0
$root = $env:EPUB3_INSTALL_PATH
$desktop = [Environment]::GetFolderPath('DesktopDirectory')
$wsh = New-Object -ComObject WScript.Shell
foreach ($action in 'Start', 'Stop') {
    $path = Join-Path $desktop "$action Abogen EPUB 3.lnk"
    $shortcut = $wsh.CreateShortcut($path)
    $exe = Join-Path $root 'venv\Scripts\pythonw.exe'
    if ((Test-Path -LiteralPath $path) -and ($shortcut.TargetPath -ne $exe)) {
        throw "An unrelated shortcut already exists at $path."
    }
    $shortcut.TargetPath = $exe
    $shortcut.WorkingDirectory = $root
    $shortcut.Arguments = '-I "' + (Join-Path $root 'launcher.py') + '" ' + $action.ToLowerInvariant()
    $shortcut.IconLocation = (Join-Path $root 'app\abogen\assets\icon.ico') + ',0'
    $shortcut.Description = "$action Abogen EPUB 3 on 127.0.0.1 port 8808"
    $shortcut.Save()
    if (-not (Test-Path -LiteralPath $path)) { throw "Failed to create $path" }
    Write-Output $path
}
"""


def snapshot(raw):
    """Hash paths and byte contents instead of GitHub's ZIP timestamps."""
    files = {}
    prefix = f"abogen-{COMMIT}/"
    with ZipFile(io.BytesIO(raw)) as archive:
        for entry in archive.infolist():
            if entry.is_dir() or not entry.filename.startswith(prefix):
                continue
            name = entry.filename[len(prefix) :]
            if name.startswith(("abogen/", "plugins/")) or name in (
                "README.md",
                "LICENSE",
                "pyproject.toml",
            ):
                if (
                    name in files
                    or ".." in name.split("/")
                    or "\\" in name
                    or ":" in name
                ):
                    raise ValueError("Unexpected archive path.")
                files[name] = archive.read(entry)
    digest = hashlib.sha256()
    for name in sorted(files):
        digest.update(name.encode() + b"\0" + hashlib.sha256(files[name]).digest())
    if digest.hexdigest() != DIGEST:
        raise ValueError(
            "Source verification failed. No application files were unpacked."
        )
    return files


def install(root, log):
    uv = shutil.which("uv.exe")
    pwsh = shutil.which("pwsh.exe")
    if not pwsh:
        pwsh = str(Path(os.environ["ProgramFiles"]) / "PowerShell/7/pwsh.exe")
    if not uv or not Path(pwsh).is_file():
        raise RuntimeError("This installer requires uv and PowerShell 7 (pwsh.exe).")
    env = os.environ.copy()
    env.update(
        EPUB3_INSTALL_PATH=str(root),
        PYTHONUTF8="1",
        UV_HTTP_TIMEOUT="180",
        UV_NO_PROGRESS="1",
        NO_COLOR="1",
    )
    for key in ("VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME", "UV_PROJECT_ENVIRONMENT"):
        env.pop(key, None)

    def run(*args):
        command = [str(a) for a in args]
        with subprocess.Popen(
            command,
            cwd=root,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        ) as proc:
            for line in proc.stdout:
                print(line, end="")
                log.write(line)
            if proc.wait():
                raise RuntimeError(
                    f"{Path(command[0]).name} returned {proc.returncode}. See messages above."
                )

    def step(message):
        print("\n" + message)
        log.write("\n" + message + "\n")

    step(f"1/5   Verifying bundled Abogen {COMMIT[:8]} with local fixes and Opus default")
    files = snapshot(ARCHIVE.read_bytes())
    app = root / "app"
    for name, content in files.items():
        dest = app / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_bytes(content)
    shutil.copyfile(SOURCE / "launcher.py", root / "launcher.py")

    step("2/5   Preparing a dedicated Python 3.12 environment")
    venv = root / "venv"
    python = venv / "Scripts/python.exe"
    if not python.is_file():
        run(uv, "--no-config", "venv", "--python", sys.executable, venv)
    if not (python.parent / "pythonw.exe").is_file():
        raise RuntimeError("Python for Windows is missing pythonw.exe.")

    step(
        "3/5   Installing CUDA 12.8, Kokoro and Abogen dependencies. Downloads can take several minutes."
    )
    run(
        uv,
        "--no-config",
        "pip",
        "install",
        "--python",
        python,
        "--no-sources",
        "--torch-backend",
        "cu128",
        *REQUIREMENTS,
        app,
    )
    run(uv, "--no-config", "pip", "check", "--python", python)

    step("4/5   Testing the GPU, Heart voice, audio tools and Web UI")
    run(python, "-I", "-u", "-X", "utf8", root / "launcher.py", "check")
    run(
        python, "-I", "-c",
        "import sys; sys.path.insert(0, 'app'); "
        "from abogen.domain.settings_core import settings_defaults; "
        "assert settings_defaults()['output_format'] == 'opus', 'Unexpected audio default'; "
        "print('Verified new profile audio default: Opus')",
    )
    step("5/5   Creating the two desktop shortcuts")
    run(pwsh, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", SHORTCUTS)
    step(
        f"Installation complete.\nFolder   {root}\nStart    Start Abogen EPUB 3\nAddress  {URL}\nStop     Stop Abogen EPUB 3"
    )
    print(
        "Start the server using the desktop shortcut. Open the address yourself when ready."
    )


def main():
    sys.stdout.reconfigure(errors="replace")
    if (
        sys.platform != "win32"
        or sys.version_info[:2] != (3, 12)
        or sys.maxsize < 2**32
    ):
        raise RuntimeError("Use Install.cmd on 64-bit Windows with Python 3.12.")
    root = Path(os.environ["LOCALAPPDATA"]) / "Abogen-EPUB3"
    tag = root / "build.txt"
    marker = root / "install-in-progress.txt"
    if root.exists() and any(root.iterdir()):
        if tag.exists() or not marker.is_file() or marker.read_text().strip() != DIGEST:
            raise RuntimeError(
                f"This package is for a fresh installation. Existing folder left intact: {root}"
            )
    root.mkdir(parents=True, exist_ok=True)
    with exclusive(root / "server.lock") as acquired:
        if not acquired:
            raise RuntimeError(
                "Stop the patched server and close any other setup before retrying."
            )
        if tag.exists():
            raise RuntimeError("Abogen is already installed. No changes made.")
        marker.write_text(DIGEST, encoding="ascii")
        path = root / "install.log"
        print("Installation folder", root)
        print("Installation log", path)
        with path.open("w", encoding="utf-8", buffering=1) as log:
            try:
                install(root, log)
                tag.write_text(COMMIT + "\n", encoding="ascii")
                marker.unlink(missing_ok=True)
            except Exception:
                traceback.print_exc(file=log)
                raise


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"\nSetup failed. {exc}", file=sys.stderr)
        sys.exit(1)

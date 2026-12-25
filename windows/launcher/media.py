"""Use only the verified FFmpeg pair installed under Program Files."""
import hashlib
import os
import shutil
import tempfile
from zipfile import ZipFile
from pathlib import Path
import subprocess


def usable(directory):
    for name in ("ffmpeg", "ffprobe"):
        exe = directory / (name + ".exe")
        try:
            # Windows can reject even the stat of a WinGet link (WinError 448).
            if not exe.is_file():
                return False
            result = subprocess.run(
                [str(exe), "-hide_banner", "-encoders" if name == "ffmpeg" else "-version"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"Skipping inaccessible {exe}. {exc}", flush=True)
            return False
        required = (b"libopus", b"libmp3lame", b"flac", b"aac")
        if result.returncode or (name == "ffmpeg" and not all(c in result.stdout for c in required)):
            print(f"Skipping {exe}. The executable or codec check failed.", flush=True)
            return False
    return True


def download_pair(private):
    import static_ffmpeg.run as bundled

    # Archive shipped by static-ffmpeg 3.0 for win32. Do not execute changed bytes.
    expected = "92662c2241e93fe71b3f3a01e94a0b0dc8cfad726019f96b83bc109ce44c5d0b"
    private.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=private) as staging:
        path = Path(staging) / "ffmpeg.zip"
        bundled.download_file(bundled.get_platform_http_zip(), str(path))
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise RuntimeError("FFmpeg download failed verification. Check for a newer installer.")
        with ZipFile(path) as archive:
            for name in ("ffmpeg.exe", "ffprobe.exe"):
                with archive.open("win32/" + name) as src, (private / name).open("xb") as dst:
                    shutil.copyfileobj(src, dst)


def select_ffmpeg(private, *, install=False):
    if install:
        print("Downloading and verifying the private FFmpeg and ffprobe pair.", flush=True)
        download_pair(private)
    if not usable(private):
        raise RuntimeError("Private FFmpeg or ffprobe failed validation. Rerun Abogen Setup to repair.")
    os.environ["PATH"] = str(private) + os.pathsep + os.environ.get("PATH", "")
    os.environ["ABOGEN_FFMPEG_DIR"] = str(private)
    print("FFmpeg and ffprobe directory", private, flush=True)
    return private

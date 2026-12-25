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


# static-ffmpeg 3.0 Windows release. Verify installed binaries before reuse.
ARCHIVE_HASH = "92662c2241e93fe71b3f3a01e94a0b0dc8cfad726019f96b83bc109ce44c5d0b"
EXECUTABLES = {
    "ffmpeg.exe": "5af82a0d4fe2b9eae211b967332ea97edfc51c6b328ca35b827e73eac560dc0d",
    "ffprobe.exe": "192a1d6899059765ac8c39764fc3148d4e6049955956dc2029f81f4bd6a8972d",
}


def verified(path, digest):
    if path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


def download_pair(private, cache=None):
    import static_ffmpeg.run as bundled

    private.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=private) as staging:
        folder = cache if cache is not None else Path(staging)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "ffmpeg.zip"
        if not verified(path, ARCHIVE_HASH):
            print("Downloading and verifying the private FFmpeg archive.", flush=True)
            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                part = Path(tmp) / "ffmpeg.zip"
                bundled.download_file(bundled.get_platform_http_zip(), str(part))
                if not verified(part, ARCHIVE_HASH):
                    raise RuntimeError("FFmpeg download failed verification. Check for a newer installer.")
                part.replace(path)
        else:
            print("Reusing the verified FFmpeg archive.", flush=True)
        with ZipFile(path) as archive:
            for name, expected in EXECUTABLES.items():
                # Stage beside the target so the files inherit its read permissions.
                with tempfile.NamedTemporaryFile(dir=private, delete=False) as dst:
                    staged = Path(dst.name)
                try:
                    with archive.open("win32/" + name) as src, staged.open("wb") as out:
                        shutil.copyfileobj(src, out)
                    if not verified(staged, expected):
                        raise RuntimeError(f"Invalid {name} in the FFmpeg archive.")
                    staged.replace(private / name)
                finally:
                    staged.unlink(missing_ok=True)


def select_ffmpeg(private, *, install=False, cache=None):
    if install:
        if all(verified(private / name, digest) for name, digest in EXECUTABLES.items()):
            print("Reusing verified FFmpeg and ffprobe.", flush=True)
        else:
            download_pair(private, cache)
    if not usable(private):
        raise RuntimeError("Private FFmpeg or ffprobe failed validation. Rerun Abogen Setup to repair.")
    os.environ["PATH"] = str(private) + os.pathsep + os.environ.get("PATH", "")
    os.environ["ABOGEN_FFMPEG_DIR"] = str(private)
    print("FFmpeg and ffprobe directory", private, flush=True)
    return private

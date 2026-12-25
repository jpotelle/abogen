"""Install the bundled kt-dev tree into a verified per-user location."""
from contextlib import contextmanager
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import traceback
from zipfile import ZipFile

SOURCE = Path(__file__).resolve().parent
MODEL = "https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl"
REQUIREMENTS = ["kokoro==0.9.4", "misaki==0.9.4",
                "transformers==4.57.6", "static-ffmpeg==3.0", MODEL]
OWNED = ("app", "tools", "venv", "installation.json")


def metadata(root, cache, output, local, commit):
    data = local / "Abogen"
    return dict(schema=1, install=str(root), commit=commit, data=str(data),
                reviews=str(local / "ChapterReview"), cache=str(cache), output=str(output),
                python=str(root / "venv/Scripts/python.exe"),
                ports={"abogen": 8808, "review": 8810})


def overlaps(a, b):
    return a.is_relative_to(b) or b.is_relative_to(a)


def preflight(meta, registered):
    root, data, reviews, cache, output = [Path(meta[k]).resolve() for k in
                                          ("install", "data", "reviews", "cache", "output")]
    if root == root.parent or any(overlaps(root, d) for d in (data, reviews, cache, output)):
        raise ValueError("Choose a separate program folder outside all data, cache and output folders.")
    if overlaps(cache, output) or any(overlaps(d, target) for d in (cache, output)
                                      for target in (reviews, data / "settings", data / "queue",
                                                     data / "uploads", data / "run", data / "logs")):
        raise ValueError("Use separate folders for settings, reviews, cache and output.")
    if registered and Path(registered).resolve() != root:
        raise ValueError("Use the registered program folder for repair or uninstall Abogen first.")
    if root.exists() and any(root.iterdir()):
        if not registered:
            raise ValueError("An unrelated folder already exists. Select an empty installation folder.")
        if (root / "installation.json").exists():
            prior = json.loads((root / "installation.json").read_text(encoding="utf-8"))
            if prior.get("schema") != 1 or Path(prior["install"]).resolve() != root:
                raise ValueError("The installation metadata does not match this folder.")
    for folder in (root, data, reviews, cache, output):
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=folder) as stream:
            stream.write(b"ok")
    for folder, gib in ((root, 10), (cache, 2), (output, 1)):
        if shutil.disk_usage(folder).free < gib * 1024**3:
            raise OSError(f"Setup needs at least {gib} GiB free on the drive containing {folder}.")


@contextmanager
def replace_installation(root):
    """Keep the old working environment until the new one passes verification."""
    previous = Path(tempfile.mkdtemp(prefix=".previous-", dir=root))
    moved = []
    try:
        for name in OWNED:
            if (root / name).exists():
                (root / name).rename(previous / name)
                moved.append(name)
        try:
            yield
        except BaseException:
            for name in OWNED:
                item = root / name
                if item.exists():
                    item.rename(previous / ("failed-" + name))
            raise
    except BaseException:
        # Keep the backup on disk if Windows locks a file during restoration.
        for name in moved:
            (previous / name).rename(root / name)
        shutil.rmtree(previous, ignore_errors=True)
        raise
    else:
        shutil.rmtree(previous, ignore_errors=True)


def run(*args):
    subprocess.run([str(a) for a in args], check=True, stdin=subprocess.DEVNULL,
                   stdout=sys.stdout, stderr=subprocess.STDOUT)


def torch_backend():
    """Probe the installed driver without installing or modifying drivers."""
    try:
        driver = ctypes.WinDLL("nvcuda.dll")
        count = ctypes.c_int()
        if (driver.cuInit(0) == 0 and driver.cuDeviceGetCount(ctypes.byref(count)) == 0
                and count.value > 0):
            return "cu128"
    except (AttributeError, OSError):
        pass
    return "cpu"


def install(root, cache, output, commit, digest, registered, uv):
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or sys.maxsize < 2**32:
        raise RuntimeError("Expected 64-bit Python 3.12 on Windows.")
    archive = SOURCE / "source.zip"
    if hashlib.sha256(archive.read_bytes()).hexdigest() != digest.lower():
        raise RuntimeError("The bundled source did not pass verification. Download Setup again.")
    backend = torch_backend()
    print("PyTorch backend", backend, flush=True)
    meta = metadata(root, cache, output, Path(os.environ["LOCALAPPDATA"]), commit)
    preflight(meta, registered)
    import socket
    for name, port in meta["ports"].items():
        with socket.socket() as probe:
            try:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                probe.bind(("127.0.0.1", port))
            except OSError as exc:
                raise RuntimeError(f"Port {port} is in use. Stop the existing {name} server and retry.") from exc
    for key in list(os.environ):
        if key.startswith(("UV_", "PIP_", "ABOGEN_")) or key in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"):
            del os.environ[key]
    os.environ.update(UV_HTTP_TIMEOUT="180", UV_NO_PROGRESS="1", UV_LINK_MODE="copy",
                      UV_CACHE_DIR=str(cache / "uv"), PYTHONUTF8="1")
    # Never mark a pre-existing shared cache for removal.
    cache_marker = cache / ".abogen-private-cache"
    if not any(cache.iterdir()):
        cache_marker.write_text(str(root), encoding="utf-8")
    with replace_installation(root):
        app = root / "app"
        with ZipFile(archive) as src:
            src.extractall(app)
        tools = root / "tools"
        tools.mkdir()
        shutil.copyfile(uv, tools / "uv.exe")
        # Use the complete uv-managed standalone distribution, including Tk.
        shutil.copytree(sys.base_prefix, tools / "python")
        python = root / "venv/Scripts/python.exe"
        run(uv, "--no-config", "venv", "--python", tools / "python/python.exe", root / "venv")
        if not python.with_name("pythonw.exe").is_file():
            raise RuntimeError("Missing windowless Python executable.")
        print("Installing PyTorch, Kokoro, English grammar model and project dependencies", flush=True)
        run(uv, "--no-config", "pip", "install", "--python", python, "--no-sources",
            "--torch-backend", backend, f"torch==2.11.0+{backend}", *REQUIREMENTS, app)
        run(uv, "--no-config", "pip", "check", "--python", python)
        manifest = root / "installation.json"
        manifest.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        run(python, "-I", "-u", "-X", "utf8", app / "windows/launcher/launcher.py", "check", manifest)
        print("Verified Abogen", commit, flush=True)


if __name__ == "__main__":
    with (SOURCE / "provision.log").open("w", encoding="utf-8", buffering=1) as log:
        sys.stdout = sys.stderr = log
        try:
            install(*(Path(s).resolve() for s in sys.argv[1:4]), *sys.argv[4:])
        except BaseException as exc:
            traceback.print_exc()
            (SOURCE / "error.txt").write_text(str(exc)[:600], encoding="utf-8-sig")
            sys.exit(1)

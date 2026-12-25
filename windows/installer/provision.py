"""Install the bundled kt-dev tree into a verified per-user location."""
from collections import deque
from contextlib import contextmanager, ExitStack
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time
import traceback
from zipfile import ZipFile

SOURCE = Path(__file__).resolve().parent
MODEL = "https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl"
REQUIREMENTS = ["kokoro==0.9.4", "misaki==0.9.4",
                "transformers==4.57.6", "static-ffmpeg==3.0", MODEL]
OWNED = ("app", "tools", "venv", "installation.json")


class SetupError(RuntimeError):
    """A stable, user-visible failure code and the underlying cause."""

    def __init__(self, code, message):
        super().__init__(f"[{code}] {message}")


@contextmanager
def stage(code, description):
    print(f"[{code}] {description}", flush=True)
    try:
        yield
    except SetupError:
        raise
    except PermissionError as exc:
        raise SetupError(code + "-ACCESS", f"{description}. Access denied. {exc}") from exc
    except Exception as exc:
        raise SetupError(code, f"{description}. {exc}") from exc


def metadata(root, cache, output, local, commit):
    data = local / "Abogen"
    return dict(schema=1, install=str(root), commit=commit, data=str(data),
                reviews=str(local / "ChapterReview"), cache=str(cache), output=str(output),
                python=str(root / "venv/Scripts/python.exe"),
                ports={"abogen": 37847, "review": 42763})


def overlaps(a, b):
    return a.is_relative_to(b) or b.is_relative_to(a)


def check_ports(ports):
    """Probe both IPv4 listeners together, then release them even on failure."""
    failures = []
    with ExitStack() as sockets:
        for key, label, code in (("abogen", "Abogen", "P06"), ("review", "ChapterReview", "P07")):
            port = ports[key]
            endpoint = f"{label} at 127.0.0.1:{port}"
            print(f"[{code}] Checking {endpoint}", flush=True)
            try:
                probe = sockets.enter_context(socket.socket())
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                probe.bind(("127.0.0.1", port))
            except OSError as exc:
                number = getattr(exc, "winerror", None) or exc.errno
                if number in (10048, errno.EADDRINUSE):
                    suffix, message = "INUSE", "port already in use. Close the program using it and retry."
                elif number in (10013, errno.EACCES):
                    suffix, message = "DENIED", "port access denied. Check for an exclusive listener or reserved port."
                else:
                    suffix, message = "BIND", f"cannot bind the port. {exc}"
                failures.append(SetupError(f"{code}-{suffix}", f"{endpoint} - {message}"))
                print(f"Socket error for {endpoint}: {exc}", flush=True)
    if len(failures) == 1:
        raise failures[0]
    if failures:
        raise SetupError("PORTS", "Both HTTP ports are unavailable.\n" + "\n".join(map(str, failures)))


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
            raise SetupError("P05", f"Setup needs at least {gib} GiB free on the drive containing {folder}.")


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


def command_error(code, description, status, lines):
    reason = ""
    suffix = ""
    patterns = (
        ("TLS", ("certificate verify", "invalid peer certificate", "unknownissuer", "unknown issuer")),
        ("DNS", ("dns error", "name resolution", "no such host", "getaddrinfo failed")),
        ("TIMEOUT", ("timed out", "timeout was reached")),
        ("SPACE", ("no space left", "not enough space", "os error 112")),
        ("ACCESS", ("access is denied", "permission denied", "os error 5)")),
        ("RESOLVE", ("no solution found", "dependencies are unsatisfiable")),
        ("FETCH", ("failed to fetch", "failed to download", "failed to connect")),
    )
    for key, terms in patterns:
        reason = next((line for line in reversed(lines) if any(t in line.lower() for t in terms)), "")
        if reason:
            suffix = "-" + key
            break
    detail = reason or next((line for line in reversed(lines) if line.strip()), "No diagnostic output.")
    return SetupError(code + suffix, f"{description} failed (exit {status}). {detail[:350]}")


@contextmanager
def progress_timer(interval=15):
    """Keep the wizard active when a large download or model check is quiet."""
    done = Event()
    start = time.monotonic()

    def report():
        while not done.wait(interval):
            elapsed = int(time.monotonic() - start)
            print(f"Still running ({elapsed // 60}m {elapsed % 60:02d}s elapsed)", flush=True)

    timer = Thread(target=report, daemon=True)
    timer.start()
    try:
        yield
    finally:
        done.set()
        timer.join()


def run(code, description, *args):
    with stage(code, description), progress_timer():
        recent = deque(maxlen=60)
        with subprocess.Popen([str(a) for a in args], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf-8", errors="replace") as proc:
            for line in proc.stdout:
                print(line, end="", flush=True)
                recent.append(line.strip())
                if line.startswith("[V") and "] " in line:
                    code, description = line.strip()[1:].split("] ", 1)
            status = proc.wait()
        if status:
            raise command_error(code, description, status, recent)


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
        raise SetupError("P01", "Expected 64-bit Python 3.12 on Windows.")
    archive = SOURCE / "source.zip"
    if hashlib.sha256(archive.read_bytes()).hexdigest() != digest.lower():
        raise SetupError("P02", "The bundled source did not pass verification. Download Setup again.")
    meta = metadata(root, cache, output, Path(os.environ["LOCALAPPDATA"]), commit)
    check_ports(meta["ports"])
    with stage("P04", "Checking installation, cache and output folders"):
        preflight(meta, registered)
    backend = torch_backend()
    print("PyTorch backend", backend, flush=True)
    for key in list(os.environ):
        if key.startswith(("UV_", "PIP_", "ABOGEN_")) or key in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"):
            del os.environ[key]
    os.environ.update(UV_HTTP_TIMEOUT="180", UV_HTTP_RETRIES="3", UV_NO_PROGRESS="1", UV_LINK_MODE="copy",
                      UV_CACHE_DIR=str(cache / "uv"), PYTHONUTF8="1")
    run("P08", "Checking the bundled uv executable", uv, "--version")
    # Never mark a pre-existing shared cache for removal.
    cache_marker = cache / ".abogen-private-cache"
    if not any(cache.iterdir()):
        cache_marker.write_text(str(root), encoding="utf-8")
    with stage("P09", "Preparing program files and rollback backup"), replace_installation(root):
        app = root / "app"
        with stage("P10", "Extracting application files"), ZipFile(archive) as src:
            src.extractall(app)
        tools = root / "tools"
        tools.mkdir()
        shutil.copyfile(uv, tools / "uv.exe")
        with stage("P11", "Copying the bundled Python runtime"):
            shutil.copytree(sys.base_prefix, tools / "python")
        python = root / "venv/Scripts/python.exe"
        run("P12", "Creating the private Python environment", uv, "--no-config", "venv", "--python", tools / "python/python.exe", root / "venv")
        if not python.with_name("pythonw.exe").is_file():
            raise SetupError("P13", "Missing windowless Python executable.")
        print("Installing PyTorch, Kokoro, Misaki, Transformers, static-ffmpeg and the English spaCy model.", flush=True)
        run("P14", f"Installing dependencies for {backend}", uv, "--no-config", "pip", "install", "--python", python, "--no-sources",
            "--torch-backend", backend, f"torch==2.11.0+{backend}", *REQUIREMENTS, app)
        run("P15", "Checking installed package versions", uv, "--no-config", "pip", "check", "--python", python)
        manifest = root / "installation.json"
        with stage("P16", "Writing installation.json"):
            manifest.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        run("P17", "Checking Abogen and ChapterReview", python, "-I", "-u", "-X", "utf8", app / "windows/launcher/launcher.py", "check", manifest)
        check_ports(meta["ports"])
        print("Verified Abogen", commit, flush=True)


if __name__ == "__main__":
    try:
        print(f"Bundled Python {sys.version} from {sys.executable}", flush=True)
        with stage("P03", "Reading setup arguments and source archive"):
            install(*(Path(s).resolve() for s in sys.argv[1:4]), *sys.argv[4:])
    except Exception as exc:
        traceback.print_exc()
        (SOURCE / "error.txt").write_text(str(exc)[:650], encoding="utf-8")
        sys.exit(1)

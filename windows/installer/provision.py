"""Install the bundled kt-dev tree into a verified machine location."""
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


def metadata(root, common, commit):
    return dict(schema=2, install=str(root), commit=commit,
                models=str(common / "Abogen/models"),
                python=str(root / "venv/Scripts/python.exe"),
                ports={"abogen": 37847, "review": 42763})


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


def create_model_root(folder):
    """Create a machine-owned ProgramData folder with read-only access for users."""
    from ctypes import byref, c_void_p, c_wchar_p, wintypes

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("descriptor", c_void_p), ("inherit", wintypes.BOOL)]

    api = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    # Owner Administrators, protected DACL. Only SYSTEM and Administrators can write.
    policy = "O:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;BU)"
    owner_and_dacl = 0x01 | 0x04

    def canonical(descriptor):
        result = c_wchar_p()
        if not api.ConvertSecurityDescriptorToStringSecurityDescriptorW(
                descriptor, 1, owner_and_dacl, byref(result), None):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return result.value
        finally:
            kernel.LocalFree(result)

    descriptor = c_void_p()
    if not api.ConvertStringSecurityDescriptorToSecurityDescriptorW(policy, 1, byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        attrs = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
        # New folders receive the protected descriptor atomically. An existing
        # folder instead needs an explicit check before Setup can reuse it.
        if kernel.CreateDirectoryW(str(folder), byref(attrs)):
            return
        error = ctypes.get_last_error()
        if error != 183:  # ERROR_ALREADY_EXISTS
            raise ctypes.WinError(error)
        if folder.is_symlink() or folder.is_junction() or not folder.is_dir():
            raise ValueError(f"Expected a regular machine folder at {folder}.")
        # ProgramData permits directory creation by ordinary users. Never adopt
        # an existing user-owned or user-writable tree for elevated model checks.
        actual = c_void_p()
        error = api.GetNamedSecurityInfoW(str(folder), 1, owner_and_dacl,
                                          None, None, None, None, byref(actual))
        if error:
            raise ctypes.WinError(error)
        try:
            if canonical(actual).replace("D:PAI(", "D:P(") != canonical(descriptor):
                raise PermissionError(f"Unexpected owner or permissions on {folder}.")
        finally:
            kernel.LocalFree(actual)
    finally:
        kernel.LocalFree(descriptor)


def preflight(meta, registered):
    root = Path(meta["install"])
    shared = Path(meta["models"]).parent
    if root == root.parent or root.is_relative_to(shared) or shared.is_relative_to(root):
        raise ValueError("Program and shared model folders must be separate.")
    if registered and Path(registered) != root:
        raise ValueError("The registered program folder does not match the machine installation.")
    if root.exists() and any(item.name != "logs" for item in root.iterdir()):
        if not registered:
            raise ValueError("An unrelated folder already exists at the program location.")
        prior = json.loads((root / "installation.json").read_text(encoding="utf-8"))
        if prior.get("schema") != 2 or Path(prior["install"]) != root:
            raise ValueError("The installation metadata does not match this folder.")
    root.mkdir(parents=True, exist_ok=True)
    with stage("P18", f"Checking shared model folder permissions in {shared}"):
        create_model_root(shared)
    for folder, gib in ((root, 10), (shared, 1)):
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


def install(root, common, commit, digest, registered, uv):
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or sys.maxsize < 2**32:
        raise SetupError("P01", "Expected 64-bit Python 3.12 on Windows.")
    archive = SOURCE / "source.zip"
    if hashlib.sha256(archive.read_bytes()).hexdigest() != digest.lower():
        raise SetupError("P02", "The bundled source did not pass verification. Download Setup again.")
    meta = metadata(root, common, commit)
    check_ports(meta["ports"])
    with stage("P04", "Checking Program Files and shared model storage"):
        preflight(meta, registered)
    for key in list(os.environ):
        if key.startswith(("UV_", "PIP_", "ABOGEN_", "HF_", "HUGGINGFACE_", "TRANSFORMERS_", "TORCH_")) or key in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"):
            del os.environ[key]
    # Do not resolve commands or import settings from the installing user's profile.
    system = Path(os.environ["SystemRoot"])
    cache = SOURCE / "cache"
    profile = SOURCE / "profile"
    for folder in (profile / "Local", profile / "Roaming"):
        folder.mkdir(parents=True, exist_ok=True)
    os.environ.update(PATH=os.pathsep.join(map(str, (system / "System32", system))),
                      HOME=str(profile), USERPROFILE=str(profile), TEMP=str(SOURCE), TMP=str(SOURCE),
                      APPDATA=str(profile / "Roaming"), LOCALAPPDATA=str(profile / "Local"),
                      HF_HOME=str(cache / "hf"), HF_HUB_OFFLINE="1",
                      UV_HTTP_TIMEOUT="180", UV_HTTP_RETRIES="3", UV_NO_PROGRESS="1", UV_LINK_MODE="copy",
                      UV_CACHE_DIR=str(cache / "uv"), PYTHONUTF8="1")
    run("P08", "Checking the bundled uv executable", uv, "--version")
    backend = torch_backend()
    print("PyTorch backend", backend, flush=True)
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
            install(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:])
    except Exception as exc:
        traceback.print_exc()
        (SOURCE / "error.txt").write_text(str(exc)[:650], encoding="utf-8")
        sys.exit(1)

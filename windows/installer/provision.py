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
MODEL_VERSION = "3.8.0"
MODEL = ("https://github.com/explosion/spacy-models/releases/download/"
         f"en_core_web_sm-{MODEL_VERSION}/en_core_web_sm-{MODEL_VERSION}-py3-none-any.whl")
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


def preflight(meta, registered, mode="fresh"):
    root = Path(meta["install"])
    shared = Path(meta["models"]).parent
    if root == root.parent or root.is_relative_to(shared) or shared.is_relative_to(root):
        raise ValueError("Program and shared model folders must be separate.")
    if registered and Path(registered) != root:
        raise ValueError("The registered program folder does not match the machine installation.")
    if root.exists() and any(item.name != "logs" for item in root.iterdir()):
        if not registered:
            raise ValueError("An unrelated folder already exists at the program location.")
        try:
            prior = json.loads((root / "installation.json").read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError) as exc:
            if mode != "repair":
                raise SetupError("P04-MANIFEST", "Installation metadata is missing or damaged. Select Repair.") from exc
        else:
            if not isinstance(prior, dict) or prior.get("schema") != 2 or Path(prior.get("install", "")) != root:
                raise ValueError("The installation metadata does not match this folder.")
    root.mkdir(parents=True, exist_ok=True)
    with stage("P18", f"Checking shared model folder permissions in {shared}"):
        create_model_root(shared)
        for folder in (shared / "downloads", shared / "downloads/uv"):
            if folder.is_symlink() or (hasattr(folder, "is_junction") and folder.is_junction()):
                raise ValueError(f"Expected a regular cache folder at {folder}.")
            folder.mkdir(exist_ok=True)
    check_space(root, 1 if mode == "update" else 10)
    check_space(shared, 1)


@contextmanager
def replace_installation(root, names=OWNED):
    """Keep the old working environment until the new one passes verification."""
    previous = Path(tempfile.mkdtemp(prefix=".previous-", dir=root))
    moved = []
    try:
        for name in names:
            if (root / name).exists():
                (root / name).rename(previous / name)
                moved.append(name)
        try:
            yield previous
        except BaseException:
            for name in names:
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


def same_file(first, second):
    if not first.is_file() or first.is_symlink() or first.stat().st_size != second.stat().st_size:
        return False
    with first.open("rb") as a, second.open("rb") as b:
        return hashlib.file_digest(a, "sha256").digest() == hashlib.file_digest(b, "sha256").digest()


def runtime_matches(tools):
    return all(same_file(tools / "python" / name, Path(sys.base_prefix) / name)
               for name in ("python.exe", "pythonw.exe", "python312.dll"))


def dependency_args(python, backend):
    return ["pip", "install", "--python", python, "--no-sources",
            "--torch-backend", backend, f"torch==2.11.0+{backend}", *REQUIREMENTS]


def packages_current(uv, python, backend, app):
    """Ask the bundled uv about the installed packages, including pre-cache installs."""
    # Use the model's installed distribution name for the offline probe. A URL
    # requirement can otherwise trigger a lookup even for a matching wheel.
    args = dependency_args(python, backend)
    args[args.index(MODEL)] = f"en-core-web-sm=={MODEL_VERSION}"
    cmd = [uv, "--no-config", "--offline", *args, "--dry-run", "--output-format", "json",
           "-r", app / "pyproject.toml"]
    result = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, encoding="utf-8", errors="replace")
    if result.returncode:
        print("The installed packages need further checks. Resolving dependencies with uv.", flush=True)
        return False
    plan = json.loads(result.stdout)
    return plan.get("dry_run") is True and plan.get("changes") == []


def check_space(folder, gib):
    if shutil.disk_usage(folder).free < gib * 1024**3:
        raise SetupError("P05", f"Setup needs at least {gib} GiB free on the drive containing {folder}.")


def prepare_environment(stack, root, uv, mode, backend):
    tools, app, python = root / "tools", root / "app", root / "venv/Scripts/python.exe"
    rebuild = mode != "update" or not runtime_matches(tools)
    if rebuild or not same_file(tools / "uv.exe", uv):
        previous = stack.enter_context(replace_installation(root, ("tools",)))
        tools.mkdir()
        shutil.copyfile(uv, tools / "uv.exe")
        with stage("P11", "Copying the bundled Python runtime"):
            shutil.copytree(sys.base_prefix, tools / "python")
        # The launcher checks both executable hashes before running them.
        pair = previous / "tools/ffmpeg/win32"
        if pair.is_dir():
            target = tools / "ffmpeg/win32"
            target.mkdir(parents=True)
            for name in ("ffmpeg.exe", "ffprobe.exe"):
                if (pair / name).is_file():
                    shutil.copyfile(pair / name, target / name)
    else:
        print("Reusing installed Python and uv.", flush=True)

    rebuild = rebuild or not all(path.is_file() for path in
                                  (python, python.with_name("pythonw.exe"), root / "venv/pyvenv.cfg"))
    if not rebuild:
        with stage("P19", "Checking installed packages offline"):
            if packages_current(uv, python, backend, app):
                print("All dependencies satisfied. Keeping the existing environment.", flush=True)
                return

    check_space(root, 10)
    previous = stack.enter_context(replace_installation(root, ("venv",)))
    if rebuild:
        run("P12", "Creating the private Python environment", uv, "--no-config", "venv",
            "--python", tools / "python/python.exe", root / "venv")
    else:
        # Work at the final absolute path. uv can leave satisfied packages alone
        # while the original environment stays untouched until verification.
        with stage("P12", "Backing up the environment before updating packages"):
            shutil.copytree(previous / "venv", root / "venv")
    if not python.with_name("pythonw.exe").is_file():
        raise SetupError("P13", "Missing windowless Python executable.")
    run("P14", f"Installing dependencies for {backend}", uv, "--no-config",
        *dependency_args(python, backend), "--reinstall-package", "abogen", app)


def install(root, common, commit, digest, registered, uv, mode):
    root, common, uv = Path(root), Path(common), Path(uv)
    valid_modes = ("update", "repair") if registered else ("fresh",)
    if mode not in valid_modes:
        raise SetupError("P03-MODE", "Setup mode does not match the machine registration.")
    print(f"Installation mode: {mode}", flush=True)
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or sys.maxsize < 2**32:
        raise SetupError("P01", "Expected 64-bit Python 3.12 on Windows.")
    archive = SOURCE / "source.zip"
    if hashlib.sha256(archive.read_bytes()).hexdigest() != digest.lower():
        raise SetupError("P02", "The bundled source did not pass verification. Download Setup again.")
    meta = metadata(root, common, commit)
    check_ports(meta["ports"])
    with stage("P04", "Checking Program Files and shared model storage"):
        preflight(meta, registered, mode)
    for key in list(os.environ):
        if key.startswith(("UV_", "PIP_", "ABOGEN_", "HF_", "HUGGINGFACE_", "TRANSFORMERS_", "TORCH_")) or key in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"):
            del os.environ[key]
    # Do not resolve commands or import settings from the installing user's profile.
    system = Path(os.environ["SystemRoot"])
    downloads = common / "Abogen/downloads"
    print(f"Shared download cache: {downloads}", flush=True)
    profile = SOURCE / "profile"
    for folder in (profile / "Local", profile / "Roaming"):
        folder.mkdir(parents=True, exist_ok=True)
    os.environ.update(PATH=os.pathsep.join(map(str, (system / "System32", system))),
                      HOME=str(profile), USERPROFILE=str(profile), TEMP=str(SOURCE), TMP=str(SOURCE),
                      APPDATA=str(profile / "Roaming"), LOCALAPPDATA=str(profile / "Local"),
                      HF_HOME=str(profile / "hf"), HF_HUB_OFFLINE="1",
                      UV_HTTP_TIMEOUT="180", UV_HTTP_RETRIES="3", UV_NO_PROGRESS="1", UV_LINK_MODE="copy",
                      UV_CACHE_DIR=str(downloads / "uv"), PYTHONUTF8="1")
    run("P08", "Checking the bundled uv executable", uv, "--version")
    backend = torch_backend()
    print("PyTorch backend", backend, flush=True)
    with stage("P09", "Preparing program files and rollback backup"), ExitStack() as stack:
        stack.enter_context(replace_installation(root, ("app", "installation.json")))
        app = root / "app"
        with stage("P10", "Extracting application files"), ZipFile(archive) as src:
            src.extractall(app)
        prepare_environment(stack, root, uv, mode, backend)
        python = Path(meta["python"])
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
            install(*sys.argv[1:])
    except Exception as exc:
        traceback.print_exc()
        (SOURCE / "error.txt").write_text(str(exc)[:650], encoding="utf-8")
        sys.exit(1)

"""Private, per-installation launcher for the Abogen EPUB 3 test build."""

from contextlib import contextmanager
import ctypes
import os
from pathlib import Path
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parent
APP = ROOT / "app"
HOST, PORT = "127.0.0.1", 8808
URL = f"http://{HOST}:{PORT}/"
STOP = ROOT / "stop.request"
LOG = ROOT / "server.log"
NAME = "Abogen EPUB 3"


def alert(message):
    if os.name == "nt":
        ctypes.windll.user32.MessageBoxW(None, str(message), NAME, 0x40)
    else:
        print(message, file=sys.stderr)


@contextmanager
def exclusive(path):
    """A released lock does not depend on a stale PID or a process name."""
    with path.open("a+b") as f:
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_NB | fcntl.LOCK_EX)
        except OSError as exc:
            if not isinstance(exc, (PermissionError, BlockingIOError)):
                raise
            yield False
        else:
            yield True


def configure():
    os.chdir(APP)
    sys.path.insert(0, str(APP))
    # Plugins are a sibling of the abogen package in this source revision.
    os.environ["PATH"] = (
        str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")
    )
    paths = {
        "DATA": "data",
        "DATA_DIR": "data",
        "SETTINGS_DIR": "data/settings",
        "QUEUE_STATE_PATH": "data/queue/queue_state.json",
        "TEMP_DIR": "cache",
        "INTERNAL_CACHE_ROOT": "cache",
        "UPLOAD_ROOT": "data/uploads",
        "OUTPUT_DIR": "output",
        "OUTPUT_ROOT": "output",
        "ENV_FILE": "data/.env",
    }
    os.environ.update(
        {"ABOGEN_" + key: str(ROOT / value) for key, value in paths.items()}
    )
    os.environ.update(
        ABOGEN_HOST=HOST,
        ABOGEN_PORT=str(PORT),
        ABOGEN_DEBUG="false",
        FLASK_DEBUG="0",
        XDG_CACHE_HOME=str(ROOT / "cache"),
        HF_HOME=str(ROOT / "cache" / "huggingface"),
    )
    for key in (
        "HF_HUB_CACHE",
        "HUGGINGFACE_HUB_CACHE",
        "TRANSFORMERS_CACHE",
        "ABOGEN_VOICE_CACHE_DIR",
        "ABOGEN_SECRET_KEY",
    ):
        os.environ.pop(key, None)
    os.environ.setdefault("HOME", str(Path.home()))


def check_install():
    configure()
    import torch

    print("PyTorch", torch.__version__, flush=True)
    if torch.__version__ != "2.11.0+cu128" or not torch.cuda.is_available():
        raise RuntimeError(
            "The new environment could not initialize PyTorch 2.11.0 with CUDA 12.8."
        )
    print("CUDA device", torch.cuda.get_device_name(0), flush=True)
    from abogen.domain.audio_sink import _ensure_ffmpeg
    from abogen.webui.app import create_app
    from plugins.kokoro import _load_kpipeline
    import subprocess
    import spacy

    if not spacy.util.is_package("en_core_web_sm"):
        raise RuntimeError("Missing English spaCy model.")
    _ensure_ffmpeg()
    for tool in ("ffmpeg", "ffprobe"):
        subprocess.run([tool, "-version"], stdout=subprocess.DEVNULL, check=True)
    print(
        "Testing Kokoro Heart on the GPU. The first run may download model files.",
        flush=True,
    )
    pipeline = _load_kpipeline()(
        lang_code="a", device="cuda", repo_id="hexgrad/Kokoro-82M"
    )
    clip = next(iter(pipeline("The orchard is quiet.", voice="af_heart")))
    if (
        clip.audio is None
        or not clip.audio.numel()
        or not torch.isfinite(clip.audio).all()
        or not clip.audio.abs().max()
    ):
        raise RuntimeError("Kokoro produced no usable audio.")
    app = create_app()
    with app.test_client() as client:
        response = client.get("/", follow_redirects=True)
        if response.status_code != 200:
            raise RuntimeError(f"Web UI returned HTTP {response.status_code}.")
    print("GPU narration, FFmpeg and Web UI checks passed.", flush=True)


def serve():
    from abogen.utils import setup_console_logging
    from abogen.webui.app import create_app
    from werkzeug.serving import make_server

    setup_console_logging()
    app = create_app()
    service = app.extensions["conversion_service"]
    # No HTTP shutdown endpoint. Only the local stop shortcut writes the request.
    with make_server(HOST, PORT, app, threaded=True) as server:
        server.timeout = 0.4
        print("Ready at", URL, flush=True)
        while True:
            if STOP.exists():
                STOP.unlink(missing_ok=True)
                if any(
                    job.status.value in ("running", "pending", "paused")
                    for job in service.list_jobs()
                ):
                    (ROOT / "busy").touch()
                else:
                    break
            server.handle_request()
    service.shutdown()
    print("Stopped.", flush=True)


def stop():
    with exclusive(ROOT / "server.lock") as free:
        if free:
            return
    busy = ROOT / "busy"
    busy.unlink(missing_ok=True)
    STOP.touch()
    for _ in range(200):
        time.sleep(0.1)
        with exclusive(ROOT / "server.lock") as free:
            if free:
                return
        if busy.is_file():
            alert(
                "Abogen is still running. Finish or cancel active, queued or paused jobs before stopping."
            )
            return
    alert(f"Shutdown is still pending. Check {LOG}")


def start():
    with exclusive(ROOT / "server.lock") as free:
        if not free:
            alert(f"Abogen EPUB 3 is already starting or running at {URL}")
            return
        STOP.unlink(missing_ok=True)
        if LOG.exists() and LOG.stat().st_size > 4_000_000:
            LOG.replace(ROOT / "server.previous.log")
        sys.stdout = sys.stderr = LOG.open(
            "a", encoding="utf-8", buffering=1, errors="replace"
        )
        sys.stdin = open(os.devnull, "r")
        print(time.strftime("\n%Y-%m-%d %H:%M:%S"), "Starting", NAME)
        configure()
        serve()


if __name__ == "__main__":
    action = sys.argv[1]
    if action == "check":
        check_install()
    else:
        try:
            if action == "start":
                start()
            elif action == "stop":
                stop()
            else:
                raise ValueError("Expected start, stop or check.")
        except BaseException as exc:
            try:
                with LOG.open("a", encoding="utf-8") as log:
                    traceback.print_exc(file=log)
            finally:
                alert(
                    f"{NAME} could not {action}. Check that port {PORT} is available.\n{exc}\n\nDetails in {LOG}"
                )
            sys.exit(1)

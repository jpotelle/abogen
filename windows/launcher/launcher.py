"""Per-user launcher. The browser runs outside either server's Windows job."""
from contextlib import contextmanager
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback
import uuid

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
HOST = "127.0.0.1"
LABELS = {"abogen": "Abogen", "review": "ChapterReview"}


def dialog(message, question=False):
    if os.name == "nt":
        # Default to No for every destructive action.
        return ctypes.windll.user32.MessageBoxW(None, str(message), "Abogen",
                                                0x134 if question else 0x40) == 6
    print(message, file=sys.stderr)
    return False


def kernel(name, result, *args):
    fn = getattr(ctypes.WinDLL("kernel32", use_last_error=True), name)
    fn.argtypes = args
    fn.restype = result
    return fn


def job_name(app, token):
    return "Local\\Abogen-" + app + "-" + uuid.UUID(token).hex


def isolate(app, token):
    """Only the server and its descendants join this unique, non-inherited job."""
    if os.name != "nt":
        return
    ptr, string, uint = ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32
    mutex = kernel("CreateMutexW", ptr, ptr, uint, string)(None, False, "Local\\KT.Abogen." + app)
    job = kernel("CreateJobObjectW", ptr, ptr, string)(None, job_name(app, token))
    if not mutex or not job:
        raise ctypes.WinError(ctypes.get_last_error())
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, Windows x64. Set only LimitFlags.
    limits = (ctypes.c_uint32 * 36)()
    limits[4] = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not kernel("SetInformationJobObject", uint, ptr, uint, ptr, uint)(
            job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel("AssignProcessToJobObject", uint, ptr, ptr)(job, -1):
        raise ctypes.WinError(ctypes.get_last_error())
    # Both handles intentionally remain open until the server exits.


def force(app, token):
    ptr, uint = ctypes.c_void_p, ctypes.c_uint32
    job = kernel("OpenJobObjectW", ptr, uint, uint, ctypes.c_wchar_p)(
        8, False, job_name(app, token))
    if job:
        try:
            if not kernel("TerminateJobObject", uint, ptr, uint)(job, 1):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            kernel("CloseHandle", uint, ptr)(job)
    elif ctypes.get_last_error() != 2:
        raise ctypes.WinError(ctypes.get_last_error())


@contextmanager
def exclusive(path):
    with path.open("a+b") as stream:
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (PermissionError, BlockingIOError):
            yield False
        else:
            yield True


def configure(meta):
    root, data, cache = (Path(meta[key]) for key in ("install", "data", "cache"))
    sys.path[:0] = [str(root / "app"), str(root / "app/tools"), str(root / "app/windows/launcher")]
    os.chdir(root / "app")
    os.environ.update(
        ABOGEN_INSTALLATION=str(root / "installation.json"),
        ABOGEN_DATA=str(data), ABOGEN_DATA_DIR=str(data),
        ABOGEN_SETTINGS_DIR=str(data / "settings"),
        ABOGEN_QUEUE_STATE_PATH=str(data / "queue/queue_state.json"),
        ABOGEN_UPLOAD_ROOT=str(data / "uploads"),
        ABOGEN_OUTPUT_ROOT=meta["output"], ABOGEN_OUTPUT_DIR=meta["output"],
        ABOGEN_TEMP_DIR=str(cache), ABOGEN_INTERNAL_CACHE_ROOT=str(cache),
        ABOGEN_ENV_FILE=str(data / ".env"), ABOGEN_HOST=HOST,
        ABOGEN_PORT=str(meta["ports"]["abogen"]), ABOGEN_DEBUG="false", FLASK_DEBUG="0",
        XDG_CACHE_HOME=str(cache), HF_HOME=str(cache / "huggingface"),
        PYTHONUTF8="1", NoDefaultCurrentDirectoryInExePath="1",
    )
    for key in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE", "TRANSFORMERS_CACHE",
                "ABOGEN_VOICE_CACHE_DIR", "ABOGEN_SECRET_KEY"):
        os.environ.pop(key, None)


def check(meta):
    print("[V01] Loading Python and speech libraries", flush=True)
    import media
    import tkinter
    import torch
    import spacy
    import ChapterReview
    from abogen.domain.settings_core import settings_defaults
    from abogen.webui.app import create_app
    from plugins.kokoro import _load_kpipeline

    from abogen.domain.device import select_device
    print("[V02] Checking PyTorch and the narration device", flush=True)
    device = select_device()
    if device == "cuda":
        print("CUDA", torch.version.cuda, torch.cuda.get_device_name(0))
    else:
        print("Using CPU narration. CUDA is unavailable.")
    meta["device"] = device
    meta["torch"] = str(torch.__version__)
    print("[V03] Locating FFmpeg and verifying audio encoders", flush=True)
    meta["ffmpeg"] = str(media.select_ffmpeg(ROOT / "tools/ffmpeg/win32", install=True))
    print("[V04] Loading the English spaCy model", flush=True)
    nlp = spacy.load("en_core_web_sm")
    if not all(nlp.has_pipe(p) for p in ("parser", "tagger")):
        raise RuntimeError("English grammar model is incomplete.")
    if settings_defaults()["output_format"] != "opus":
        raise RuntimeError("Unexpected audio default.")
    print("[V05] Checking the ChapterReview server", flush=True)
    with ChapterReview.review_server(0, Path(meta["reviews"])) as review:
        review.grammar.close()
    if not any(ChapterReview.browser_path(k) for k in ChapterReview.BROWSERS):
        print("Firefox and Chrome absent. ChapterReview will use the Windows default browser.")
    print("Checking Kokoro and downloading the Heart voice")
    print("[V06] Loading Kokoro", flush=True)
    pipeline = _load_kpipeline()(lang_code="a", device=device, repo_id="hexgrad/Kokoro-82M")
    print("[V07] Loading the Heart voice", flush=True)
    voice = pipeline.load_voice("af_heart")
    if not voice.numel() or not torch.isfinite(voice).all():
        raise RuntimeError("Kokoro Heart voice failed validation.")
    # Never start the user's stored queue during an upgrade or repair.
    import tempfile
    print("[V08] Checking the Abogen web interface", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["ABOGEN_QUEUE_STATE_PATH"] = str(Path(tmp) / "check.json")
        app = create_app({"TESTING": True})
        try:
            with app.test_client() as client:
                if client.get("/", follow_redirects=True).status_code != 200:
                    raise RuntimeError("Abogen web interface check failed.")
        finally:
            app.extensions["conversion_service"].shutdown()


@contextmanager
def server_for(app, meta):
    port = meta["ports"][app]
    if app == "review":
        import ChapterReview
        with ChapterReview.review_server(port, Path(meta["reviews"])) as server:
            try:
                yield server, lambda: "review" if server.current else ""
            finally:
                server.grammar.close()
    else:
        import media
        media.select_ffmpeg(ROOT / "tools/ffmpeg/win32")
        from abogen.webui.app import create_app
        from werkzeug.serving import make_server
        web = create_app()
        service = web.extensions["conversion_service"]
        try:
            def status():
                return "busy" if any(j.status.value in {"pending", "running", "paused"}
                                     for j in service.list_jobs()) else ""
            with make_server(HOST, port, web, threaded=True) as server:
                yield server, status
        finally:
            service.shutdown()


def serve(app, meta, state):
    with exclusive(state / "lock") as acquired:
        if not acquired:
            return
        token = uuid.uuid4().hex
        isolate(app, token)
        for name in ("ready", "stop", "blocked", "confirm"):
            (state / name).unlink(missing_ok=True)
        (state / "instance").write_text(token, encoding="ascii")
        with server_for(app, meta) as (server, status):
            server.timeout = 0.25
            (state / "ready").touch()
            try:
                while True:
                    request = state / "stop"
                    if request.exists():
                        request.unlink()
                        reason = status()
                        if not reason or (reason == "review" and (state / "confirm").exists()):
                            break
                        (state / "blocked").write_text(reason, encoding="ascii")
                    server.handle_request()
            finally:
                (state / "ready").unlink(missing_ok=True)


def running(state):
    with exclusive(state / "lock") as free:
        return not free


def stop(app, state):
    if not running(state):
        return
    token = (state / "instance").read_text(encoding="ascii")
    blocked = state / "blocked"
    blocked.unlink(missing_ok=True)
    (state / "stop").touch()
    for _ in range(150):
        time.sleep(0.1)
        if not running(state) or (state / "instance").read_text(encoding="ascii") != token:
            return
        if blocked.exists():
            reason = blocked.read_text(encoding="ascii")
            if reason == "review":
                if not dialog("A review is open. Unsaved edits may be lost. Stop ChapterReview?", True):
                    return
                if (state / "instance").read_text(encoding="ascii") != token:
                    return
                blocked.unlink(missing_ok=True)
                (state / "confirm").touch()
                (state / "stop").touch()
            elif reason == "busy":
                if dialog("Abogen has active, queued or paused work. Force stop and risk losing progress?", True):
                    force(app, token)
                return
    if dialog(f"{LABELS[app]} has not stopped. Force stop its server and workers?", True):
        force(app, token)


def start(app, meta, state, log):
    child = None
    if not running(state):
        (state / "ready").unlink(missing_ok=True)
        if log.exists() and log.stat().st_size > 4_000_000:
            log.replace(log.with_suffix(".previous.log"))
        child = subprocess.Popen([sys.executable, "-I", "-X", "utf8", str(Path(__file__).resolve()),
                                  "serve", app], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(900):
        if (state / "ready").exists() and running(state):
            break
        if child and child.poll() is not None:
            raise RuntimeError(f"Startup failed. Check port {meta['ports'][app]} and {log}")
        time.sleep(0.1)
    else:
        raise RuntimeError(f"Still starting. See {log}")
    url = f"http://{HOST}:{meta['ports'][app]}/"
    if app == "review":
        import ChapterReview
        if any(ChapterReview.browser_path(k) for k in ChapterReview.BROWSERS):
            ChapterReview.launch_browser(url, Path(meta["reviews"]), None)
            return
    os.startfile(url)


def cleanup(meta, group, local):
    """Only remove explicitly requested data. Never remove a user-selected folder."""
    import shutil
    if Path(meta["install"]) != ROOT or meta["schema"] != 1:
        raise ValueError("Cannot identify this installation.")
    if group == "settings":
        for name in ("config.json", "overrides.json"):
            (local / "Abogen/settings" / name).unlink(missing_ok=True)
        (local / "ChapterReview/settings.json").unlink(missing_ok=True)
    elif group == "reviews":
        for path in (local / "ChapterReview/Reviews").glob("*.chapterreview.json"):
            path.unlink()
    elif group == "cache":
        folder = Path(meta["cache"])
        marker = folder / ".abogen-private-cache"
        if marker.is_file() and marker.read_text(encoding="utf-8") == str(ROOT):
            for name in ("uv", "huggingface"):
                path = folder / name
                if path.exists() and not Path(meta["output"]).resolve().is_relative_to(path.resolve()):
                    shutil.rmtree(path)
            marker.unlink()


def main():
    action, app = sys.argv[1:3]
    if action == "cleanup":
        meta = json.loads((ROOT / "installation.json").read_text(encoding="utf-8"))
        cleanup(meta, app, Path(os.environ["LOCALAPPDATA"]))
        return
    if action == "check":
        path = Path(app)
        meta = json.loads(path.read_text(encoding="utf-8"))
        configure(meta)
        check(meta)
        path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return
    meta = json.loads((ROOT / "installation.json").read_text(encoding="utf-8"))
    if Path(meta["install"]) != ROOT or meta["schema"] != 1:
        raise RuntimeError("Installation metadata mismatch. Run Setup to repair.")
    state = Path(meta["data"]) / "run" / app
    state.mkdir(parents=True, exist_ok=True)
    log = Path(meta["data"]) / "logs" / (app + ".log")
    log.parent.mkdir(parents=True, exist_ok=True)
    configure(meta)
    if action == "serve":
        sys.stdout = sys.stderr = log.open("a", encoding="utf-8", buffering=1)
        sys.stdin = open(os.devnull, "r")
        print(time.ctime(), "Starting", LABELS[app])
        serve(app, meta, state)
    else:
        with exclusive(state / "control") as acquired:
            if acquired and action == "start":
                start(app, meta, state, log)
            elif acquired and action == "stop":
                stop(app, state)


if __name__ == "__main__":
    try:
        main()
    except BaseException as exc:
        if sys.stderr:
            traceback.print_exc()
        if sys.argv[1] not in ("serve", "check"):
            dialog(f"{exc}\n\nIf needed, run Abogen Setup again to repair the installation.")
        sys.exit(1)

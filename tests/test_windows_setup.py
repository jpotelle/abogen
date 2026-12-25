"""Exercise the installer and two independent local server controls without a GPU."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
from unittest.mock import MagicMock, Mock
import urllib.request

import pytest
from tools import ChapterReview as review
from windows.installer import provision
from windows.launcher import launcher, media, models, storage


def layout(root):
    return provision.metadata(root / "Program Files/Abogen", root / "ProgramData", "f" * 40)


def test_metadata_controls_grammar_and_paths(tmp_path, monkeypatch):
    meta = layout(tmp_path)
    exe = Path(meta["python"])
    exe.parent.mkdir(parents=True)
    exe.touch()
    manifest = Path(meta["install"]) / "installation.json"
    manifest.write_text(json.dumps(meta))
    monkeypatch.setenv("ABOGEN_INSTALLATION", str(manifest))
    assert next(review.grammar_interpreters()) == ("Abogen", exe)
    assert meta["ports"] == {"abogen": 37847, "review": 42763}
    assert not {"data", "output", "reviews", "cache"} & meta.keys()
    assert meta["models"] == str(tmp_path / "ProgramData/Abogen/models")
    manifest.write_text(json.dumps(dict(meta, python=str(tmp_path / "foreign.exe"))))
    assert next(review.grammar_interpreters())[0] == "Python"


def test_preflight_rejects_foreign_and_overlapping_paths(tmp_path):
    meta = layout(tmp_path)
    root = Path(meta["install"])
    root.mkdir(parents=True)
    original = root / "original"
    original.write_text("keep")
    with pytest.raises(ValueError, match="unrelated"):
        provision.preflight(meta, "")
    for field in ("cache", "output"):
        with pytest.raises(ValueError, match="separate"):
            storage.prepare(meta, tmp_path, {**storage.defaults(tmp_path), field: str(root / "nested")})
    assert original.read_text() == "keep"


@pytest.mark.parametrize("busy", [{"abogen"}, {"review"}, {"abogen", "review"}])
def test_port_checks_report_each_conflict_and_release_probes(busy):
    with socket.socket() as a, socket.socket() as b:
        listeners = {"abogen": a, "review": b}
        ports = {}
        for key, listener in listeners.items():
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            ports[key] = listener.getsockname()[1]
        for key in listeners.keys() - busy:
            listeners[key].close()
        with pytest.raises(provision.SetupError) as caught:
            provision.check_ports(ports)
        for key, label in (("abogen", "P06-INUSE] Abogen"), ("review", "P07-INUSE] ChapterReview")):
            assert (f"[{label} at 127.0.0.1:{ports[key]}" in str(caught.value)) == (key in busy)
        for key in busy:
            assert listeners[key].getsockname()[1] == ports[key]
    provision.check_ports(ports)
    provision.check_ports(ports)


@pytest.mark.parametrize("number,suffix", [(10013, "DENIED"), (10048, "INUSE"), (10049, "BIND")])
def test_windows_port_error_codes(monkeypatch, number, suffix):
    error = OSError("socket error")
    error.winerror = number
    probe = MagicMock()
    probe.return_value.__enter__.return_value.bind.side_effect = [None, error]
    monkeypatch.setattr(socket, "socket", probe)
    with pytest.raises(provision.SetupError) as caught:
        provision.check_ports({"abogen": 37847, "review": 42763})
    assert str(caught.value).startswith(f"[P07-{suffix}] ChapterReview at 127.0.0.1:42763")


def test_failed_repair_rolls_back_only_program_files(tmp_path):
    for name in provision.OWNED:
        (tmp_path / name).write_text("original")
    with pytest.raises(RuntimeError):
        with provision.replace_installation(tmp_path):
            (tmp_path / "app").mkdir()
            (tmp_path / "venv").mkdir()
            raise RuntimeError("GPU check failed")
    assert all((tmp_path / name).read_text() == "original" for name in provision.OWNED)


def test_ffmpeg_ignores_user_path_even_if_working(tmp_path, monkeypatch):
    system = tmp_path / "user tools"
    private = tmp_path / "private"
    system.mkdir()
    for name in ("ffmpeg.exe", "ffprobe.exe"):
        (system / name).touch()
    monkeypatch.setenv("PATH", str(system))
    monkeypatch.setenv("ABOGEN_FFMPEG_DIR", "")
    probe = Mock(return_value=subprocess.CompletedProcess([], 0, b"libopus libmp3lame flac aac"))
    monkeypatch.setattr(subprocess, "run", probe)
    with pytest.raises(RuntimeError, match="Private FFmpeg"):
        media.select_ffmpeg(private)
    probe.assert_not_called()
    shutil.copytree(system, private)
    assert media.select_ffmpeg(private) == private
    assert all(Path(call.args[0][0]).parent == private for call in probe.call_args_list)
    (private / "ffprobe.exe").unlink()
    assert not media.usable(private)
    (private / "ffprobe.exe").touch()
    probe.return_value.stdout = b"no supported encoders"
    assert not media.usable(private)


def test_ffmpeg_private_download_on_setup_only(tmp_path, monkeypatch):
    private = tmp_path / "tools/ffmpeg/win32"
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("ABOGEN_FFMPEG_DIR", "")
    monkeypatch.setattr(media, "usable", lambda folder: (folder / "ffmpeg.exe").exists())
    def fetch(folder, cache):
        folder.mkdir(parents=True)
        (folder / "ffmpeg.exe").touch()

    download = Mock(side_effect=fetch)
    monkeypatch.setattr(media, "download_pair", download)
    assert media.select_ffmpeg(private, install=True) == private
    assert media.select_ffmpeg(private) == private
    download.assert_called_once_with(private, None)


def test_console_free_start_and_stop_shortcuts():
    iss = (Path(__file__).resolve().parents[1] / "windows/installer/Abogen.iss").read_text()
    shortcuts = [line for line in iss.splitlines() if line.startswith("Name: ")]
    assert len(shortcuts) == 9
    assert sum("folders abogen" in line for line in shortcuts) == 1
    for place in ("group", "commondesktop"):
        for app in ("abogen", "review"):
            for action in ("start", "stop"):
                assert sum("{" + place + "}" in line and "{#PythonW}" in line
                           and f"{action} {app}" in line for line in shortcuts) == 1


def test_setup_checks_each_server_by_its_launcher_name():
    script = (Path(provision.__file__).parent / "Abogen.iss").read_text()
    assert "\nAppMutex=" not in script
    for app, label in launcher.LABELS.items():
        assert f"CheckForMutexes('Global\\KT.Abogen.{app}')" in script
        assert f"{label} is running." in script
        assert f"Stop {label} shortcut" in script
    for event in ("InitializeSetup", "InitializeUninstall"):
        handler = script.split(f"function {event}:", 1)[1].split("end;", 1)[0]
        assert "WaitForServersToStop" in handler


def test_abogen_start_and_repeat_leave_browser_closed(tmp_path, monkeypatch):
    browser = Mock()
    monkeypatch.setattr(os, "startfile", browser, raising=False)
    ready = tmp_path / "ready"
    monkeypatch.setattr(launcher, "running", lambda state: ready.exists())
    spawn = Mock(side_effect=lambda *args, **kwargs: ready.touch())
    monkeypatch.setattr(subprocess, "Popen", spawn)
    for _ in range(2):
        launcher.start("abogen", layout(tmp_path), tmp_path, tmp_path / "log")
    spawn.assert_called_once()
    assert spawn.call_args.args[0][-2:] == ["serve", "abogen"]
    browser.assert_not_called()


def test_review_launcher_reopens_and_stops_its_own_server(tmp_path, monkeypatch):
    meta = layout(tmp_path)
    root = Path(meta["install"])
    origin = Path(__file__).resolve().parents[1]
    shutil.copytree(origin / "windows/launcher", root / "app/windows/launcher")
    (root / "app/tools").mkdir()
    shutil.copyfile(origin / "tools/ChapterReview.py", root / "app/tools/ChapterReview.py")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = meta["ports"]["review"] = probe.getsockname()[1]
    (root / "installation.json").write_text(json.dumps(meta))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    meta = storage.prepare(meta, tmp_path, review_only=True)
    state = Path(meta["data"]) / "run/review"
    other = state.parent / "abogen"
    other.mkdir(parents=True)
    script = root / "app/windows/launcher/launcher.py"
    proc = subprocess.Popen([sys.executable, "-I", str(script), "serve", "review"])
    try:
        for _ in range(200):
            if (state / "ready").exists() or proc.poll() is not None:
                break
            time.sleep(0.05)
        assert launcher.running(state)
        browser = Mock()
        monkeypatch.setattr(os, "startfile", browser, raising=False)
        monkeypatch.setitem(sys.modules, "ChapterReview", review)
        monkeypatch.setattr(review, "browser_path", lambda _: None)
        launcher.start("review", meta, state, tmp_path / "log")
        url = f"http://127.0.0.1:{port}/"
        browser.assert_called_once_with(url)
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=5) as page:
            assert b"Chapter Review" in page.read()
        launcher.stop("abogen", other)
        assert proc.poll() is None
        launcher.stop("review", state)
        assert proc.wait(timeout=5) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_machine_setup_does_not_target_user_files():
    iss = (Path(__file__).resolve().parents[1] / "windows/installer/Abogen.iss").read_text()
    for item in ("PrivilegesRequired=admin", "RedirectionGuard=yes", "DefaultDirName={autopf}",
                 "Root: HKLM", "{commondesktop}", "{commonappdata}", "Global\\KT.Abogen."):
        assert item in iss
    for old in ("HKCU", "{localappdata}", "{userdesktop}", "OfferRemoval", " cleanup "):
        assert old not in iss


def test_storage_choices_and_data_are_per_user(tmp_path):
    machine = layout(tmp_path)
    a, b = tmp_path / "alice", tmp_path / "bob"
    first = storage.prepare(machine, a)
    book = Path(first["output"]) / "existing.epub"
    book.touch()
    custom = dict(cache=str(tmp_path / "extra/cache"), output=str(tmp_path / "extra/books"))
    storage.save(machine, a, custom)
    first = storage.prepare(machine, a)
    other = storage.prepare(machine, b)
    assert book.exists()
    assert first["cache"] == custom["cache"] and first["output"] == custom["output"]
    assert other["output"] == str(b / "Abogen/output")
    assert first["models"] == other["models"] == machine["models"]
    for field in ("cache", "data", "output", "reviews"):
        assert first[field] != other[field] and field not in machine
    for name in ("logs", "settings", "uploads", "queue", "run"):
        assert (a / "Abogen" / name).is_dir()
    assert not storage.preferences(b).exists()


def test_bad_abogen_output_does_not_disable_review(tmp_path):
    path = storage.preferences(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("{")
    meta = storage.prepare(layout(tmp_path), tmp_path, review_only=True)
    assert (Path(meta["reviews"]) / "Reviews").is_dir()
    assert not Path(meta["cache"]).exists()


def test_setup_verification_uses_throwaway_profile(tmp_path, monkeypatch):
    machine = layout(tmp_path)
    root = Path(machine["install"])
    root.mkdir(parents=True)
    path = root / "installation.json"
    path.write_text(json.dumps(machine))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "administrator"))
    monkeypatch.setattr(sys, "argv", ["launcher", "check", str(path)])
    monkeypatch.setattr(launcher, "ROOT", root)
    monkeypatch.setattr(launcher, "configure", Mock())
    check = Mock(return_value={"device": "cpu"})
    monkeypatch.setattr(launcher, "check", check)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    launcher.main()
    assert not Path(check.call_args.args[0]["data"]).exists()
    assert not (tmp_path / "administrator").exists()
    assert json.loads(path.read_text()) == {**machine, "device": "cpu"}


def test_model_fetch_verifies_before_replacing_and_reuses_files(tmp_path, monkeypatch):
    import requests
    dest = tmp_path / "config.json"
    dest.write_bytes(b"old")
    digest = hashlib.sha256(b"good").hexdigest()
    fetch = MagicMock()
    response = fetch.return_value.__enter__.return_value
    response.iter_content.return_value = [b"bad"]
    monkeypatch.setattr(requests, "get", fetch)
    with pytest.raises(RuntimeError, match="SHA-256"):
        models.fetch("unused", dest, digest)
    assert dest.read_bytes() == b"old"
    response.iter_content.return_value = [b"good"]
    models.fetch("unused", dest, digest)
    models.fetch("unused", dest, digest)
    assert fetch.call_count == 2
    assert dest.read_bytes() == b"good" and not dest.is_symlink()


def test_kokoro_manifest_covers_all_voices(tmp_path, monkeypatch):
    from plugins.kokoro import PLUGIN_MANIFEST
    seen = {}
    monkeypatch.setattr(models, "fetch", lambda url, path, digest: seen.update({path: digest}))
    revision = models.install(tmp_path)
    assert len(revision) == 40
    assert all(len(digest) == 64 for digest in seen.values())
    assert tmp_path / "config.json" in seen and tmp_path / "kokoro-v1_0.pth" in seen
    assert {p.stem for p in seen if p.suffix == ".pt"} == {v.id for v in PLUGIN_MANIFEST.voices}


def test_stop_busy_requires_consent_and_targets_only_the_current_instance(tmp_path, monkeypatch):
    token = "a" * 32
    (tmp_path / "instance").write_text(token)
    monkeypatch.setattr(launcher, "running", lambda state: True)
    monkeypatch.setattr(launcher.time, "sleep", lambda _: (tmp_path / "blocked").write_text("busy"))
    terminate = Mock()
    monkeypatch.setattr(launcher, "force", terminate)
    monkeypatch.setattr(launcher, "dialog", lambda *_: False)
    launcher.stop("abogen", tmp_path)
    terminate.assert_not_called()
    monkeypatch.setattr(launcher, "dialog", lambda *_: True)
    launcher.stop("abogen", tmp_path)
    terminate.assert_called_once_with("abogen", token)


@pytest.mark.parametrize("count,expected", [(0, "cpu"), (1, "cu128")])
def test_torch_backend_on_windows(tmp_path, monkeypatch, count, expected):
    def device_count(pointer):
        pointer._obj.value = count
        return 0

    driver = Mock()
    driver.cuInit.return_value = 0
    driver.cuDeviceGetCount.side_effect = device_count
    load = Mock(return_value=driver)
    monkeypatch.setattr(provision.ctypes, "WinDLL", load, raising=False)
    assert provision.torch_backend() == expected
    load.side_effect = OSError("no driver installed")
    assert provision.torch_backend() == "cpu"


@pytest.mark.parametrize("detail,category", [
    ("dns error: no such host", "DNS"),
    ("invalid peer certificate: UnknownIssuer", "TLS"),
    ("The connection timed out", "TIMEOUT"),
    ("[WinError 5] Access is denied", "ACCESS"),
    ("no space left on device", "SPACE"),
    ("No solution found when resolving dependencies", "RESOLVE"),
    ("Failed to fetch Python packages", "FETCH"),
])
def test_dependency_failure_identifies_cause(detail, category):
    error = provision.command_error("P14", "Installing dependencies", 2,
                                    ["Failed to download", detail, "Retry later"])
    assert f"[P14-{category}]" in str(error)
    assert detail in str(error)
    assert "exit 2" in str(error)


def test_failed_child_preserves_stderr_and_actual_check(capsys):
    with pytest.raises(provision.SetupError) as caught:
        provision.run("P17", "Checking apps", sys.executable, "-u", "-c",
                      "import sys; print('[V04] Loading spaCy'); "
                      "print('Model absent.', file=sys.stderr); sys.exit(27)")
    assert str(caught.value) == "[V04] Loading spaCy failed (exit 27). Model absent."
    assert "Model absent." in capsys.readouterr().out


def test_bootstrap_uses_bundled_runtime_and_diagnostics():
    folder = Path(__file__).resolve().parents[1] / "windows"
    script = (folder / "installer/Abogen.iss").read_text()
    assert "ExecAndLogOutput(Python" in script
    assert "UV_PYTHON_INSTALL_DIR" not in script
    assert "--managed-python" not in script
    assert "Python 3.12 could not start" not in script
    for filename in ("uv.zip", "python.zip"):
        assert f'Source: "{filename}"' in script
        assert f"ExtractTemporaryFile('{filename}')" in script
        assert filename in (folder / "build.ps1").read_text()


def test_installed_pipeline_loads_regular_files_without_hub(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from plugins.kokoro import _load_kpipeline
    from abogen import voice_cache

    class Pipeline:
        def __init__(self, *, lang_code, device, repo_id, model):
            self.voices = {}
            self.repo_id = repo_id
            self.model = model

        def load_single_voice(self, name):
            return Path(name).read_bytes()

    model = Mock()
    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(AlbertModel=Mock()))
    monkeypatch.setitem(sys.modules, "kokoro", SimpleNamespace(KPipeline=Pipeline))
    monkeypatch.setitem(sys.modules, "kokoro.model", SimpleNamespace(KModel=model))
    monkeypatch.delenv("ABOGEN_KOKORO_DIR", raising=False)
    assert _load_kpipeline() is Pipeline
    monkeypatch.setenv("ABOGEN_KOKORO_DIR", str(tmp_path))
    (tmp_path / "voices").mkdir()
    (tmp_path / "voices/af_heart.pt").write_bytes(b"fixture")
    repo = "hexgrad/Kokoro-82M"
    pipeline = _load_kpipeline()(lang_code="a", device="cpu", repo_id=repo)
    model.assert_called_once_with(repo_id=repo, config=str(tmp_path / "config.json"),
                                  model=str(tmp_path / "kokoro-v1_0.pth"))
    assert pipeline.load_single_voice("af_heart") == b"fixture"
    download = Mock(side_effect=AssertionError("Unexpected Hub access"))
    monkeypatch.setattr(voice_cache, "hf_hub_download", download)
    assert not voice_cache._ensure_single_voice_asset("af_heart", repo_id=repo, cache_dir=None)
    download.assert_not_called()


def test_model_directory_redirect_rejected(tmp_path, monkeypatch):
    folder = tmp_path / "models"
    try:
        folder.symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        pytest.skip("Symbolic links unavailable")
    monkeypatch.setattr(models, "fetch", Mock(side_effect=AssertionError("Unexpected download")))
    with pytest.raises(ValueError, match="regular directories"):
        models.install(folder / "Kokoro-82M")


@pytest.mark.skipif(os.name != "nt", reason="Requires Windows NTFS permissions")
def test_reopen_machine_folder_as_administrator(tmp_path):
    if not provision.ctypes.windll.shell32.IsUserAnAdmin():
        pytest.skip("Requires an elevated account")
    folder = tmp_path / "Abogen"
    provision.create_model_root(folder)
    provision.create_model_root(folder)
    with pytest.raises(PermissionError):
        provision.create_model_root(tmp_path)

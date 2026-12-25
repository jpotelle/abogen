"""Exercise the installer and two independent local server controls without a GPU."""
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
from windows.launcher import launcher, media


def layout(root):
    return provision.metadata(root / "Programs/Abogen", root / "Abogen/cache",
                              root / "Abogen/output", root, "f" * 40)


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
    assert not Path(meta["reviews"]).is_relative_to(meta["install"])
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
            provision.preflight({**meta, field: str(root / "nested")}, "")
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


def test_ffmpeg_checks_both_tools_and_prefers_system(tmp_path, monkeypatch):
    system = tmp_path / "user tools"
    private = tmp_path / "private"
    for folder in (system, private):
        folder.mkdir()
        for name in ("ffmpeg.exe", "ffprobe.exe"):
            (folder / name).touch()
    monkeypatch.setenv("PATH", str(system))
    monkeypatch.setenv("ABOGEN_FFMPEG_DIR", "")
    probe = Mock(return_value=subprocess.CompletedProcess([], 0, b"libopus libmp3lame flac aac"))
    monkeypatch.setattr(subprocess, "run", probe)
    assert media.select_ffmpeg(private) == system
    assert probe.call_count == 2
    (system / "ffprobe.exe").unlink()
    assert media.select_ffmpeg(private) == private
    probe.return_value.stdout = b"no supported encoders"
    with pytest.raises(RuntimeError):
        media.select_ffmpeg(private)


def test_ffmpeg_private_download_on_setup_only(tmp_path, monkeypatch):
    private = tmp_path / "tools/ffmpeg/win32"
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("ABOGEN_FFMPEG_DIR", "")
    monkeypatch.setattr(media, "usable", lambda folder: (folder / "ffmpeg.exe").exists())
    def fetch(folder):
        folder.mkdir(parents=True)
        (folder / "ffmpeg.exe").touch()

    download = Mock(side_effect=fetch)
    monkeypatch.setattr(media, "download_pair", download)
    assert media.select_ffmpeg(private, install=True) == private
    assert media.select_ffmpeg(private) == private
    download.assert_called_once_with(private)


@pytest.mark.parametrize("blocked", ["ffmpeg.exe", "ffprobe.exe"])
@pytest.mark.parametrize("system_pair", [True, False])
def test_win_get_untrusted_link_is_skipped(tmp_path, monkeypatch, capsys, blocked, system_pair):
    links, system, private = tmp_path / "WinGet/Links", tmp_path / "system", tmp_path / "private"
    def populate(folder):
        folder.mkdir(parents=True)
        for name in ("ffmpeg.exe", "ffprobe.exe"):
            (folder / name).touch()

    populate(links)
    if system_pair:
        populate(system)
    original = Path.is_file

    def stat_check(path):
        if path == links / blocked:
            raise OSError(f"[WinError 448] untrusted mount point: {path}")
        return original(path)

    monkeypatch.setattr(Path, "is_file", stat_check)
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, [links, system])))
    monkeypatch.setenv("ABOGEN_FFMPEG_DIR", "")
    download = Mock(side_effect=populate)
    monkeypatch.setattr(media, "download_pair", download)
    monkeypatch.setattr(subprocess, "run", Mock(return_value=subprocess.CompletedProcess(
        [], 0, b"libopus libmp3lame flac aac")))
    expected = system if system_pair else private
    assert media.select_ffmpeg(private, install=True) == expected
    assert "WinError 448" in capsys.readouterr().out
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, [links, system])))
    assert media.select_ffmpeg(private) == expected
    assert download.call_count == (0 if system_pair else 1)


def test_console_free_start_and_stop_shortcuts():
    iss = (Path(__file__).resolve().parents[1] / "windows/installer/Abogen.iss").read_text()
    shortcuts = [line for line in iss.splitlines() if line.startswith("Name: ")]
    assert len(shortcuts) == 8
    for place in ("group", "userdesktop"):
        for app in ("abogen", "review"):
            for action in ("start", "stop"):
                assert sum("{" + place + "}" in line and "{#PythonW}" in line
                           and f"{action} {app}" in line for line in shortcuts) == 1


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


def test_uninstall_removes_only_requested_private_data(tmp_path, monkeypatch):
    meta = layout(tmp_path)
    monkeypatch.setattr(launcher, "ROOT", Path(meta["install"]))
    keep = [Path(meta["output"]) / "book.epub", Path(meta["reviews"]) / "Reviews/my-note.json",
            tmp_path / "Abogen/uploads/source.epub", tmp_path / "Abogen/queue/queue_state.json"]
    prefs = tmp_path / "Abogen/settings/config.json"
    review_file = Path(meta["reviews"]) / "Reviews/test.chapterreview.json"
    model = Path(meta["cache"]) / "huggingface/model"
    for file in keep + [prefs, review_file, model]:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.touch()
    launcher.cleanup(meta, "settings", tmp_path)
    assert not prefs.exists() and review_file.exists()
    launcher.cleanup(meta, "reviews", tmp_path)
    assert not review_file.exists()
    launcher.cleanup(meta, "cache", tmp_path)
    assert model.exists()
    (Path(meta["cache"]) / ".abogen-private-cache").write_text(meta["install"])
    launcher.cleanup(meta, "cache", tmp_path)
    assert not model.exists() and all(f.exists() for f in keep)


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

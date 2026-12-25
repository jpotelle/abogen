"""Windows maintenance paths exercised without installing system-wide packages."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from windows.installer import provision
from windows.launcher import media


@pytest.fixture
def machine(tmp_path, monkeypatch):
    root, common, bundle = tmp_path / "Program Files/Abogen", tmp_path / "ProgramData", tmp_path / "setup files"
    bundle.mkdir()
    uv = bundle / "uv.exe"
    uv.write_bytes(b"uv")
    runtime = bundle / "python"
    runtime.mkdir()
    for name in ("python.exe", "pythonw.exe", "python312.dll"):
        (runtime / name).write_bytes(b"runtime")
    with ZipFile(bundle / "source.zip", "w") as archive:
        archive.writestr("pyproject.toml", "[project]")
        archive.writestr("version", "new")
    digest = hashlib.sha256((bundle / "source.zip").read_bytes()).hexdigest()
    monkeypatch.setattr(provision, "SOURCE", bundle)
    monkeypatch.setattr(provision, "sys", Mock(platform="win32", version_info=(3, 12),
                                               maxsize=2**63 - 1, base_prefix=str(runtime)))
    monkeypatch.setattr(provision, "os", Mock(wraps=os, environ={"SystemRoot": str(tmp_path)}, pathsep=os.pathsep))
    monkeypatch.setattr(provision, "check_space", Mock())
    monkeypatch.setattr(provision, "check_ports", Mock())
    monkeypatch.setattr(provision, "torch_backend", lambda: "cu128")
    monkeypatch.setattr(provision, "create_model_root", lambda folder: folder.mkdir(parents=True, exist_ok=True))
    monkeypatch.setattr(provision, "packages_current", Mock(return_value=True))
    calls = []

    def run(code, message, *args):
        calls.append(code)
        venv = root / "venv"
        if code == "P12":
            (venv / "Scripts").mkdir(parents=True)
            for name in ("python.exe", "pythonw.exe"):
                (venv / "Scripts" / name).touch()
            (venv / "pyvenv.cfg").touch()
        if code == "P14":
            assert "torch==2.11.0+cu128" in args
            assert Path(provision.os.environ["UV_CACHE_DIR"]) == common / "Abogen/downloads/uv"
            (venv / "package").write_text("installed")
        if code == "P17":
            assert (root / "app/version").read_text() == "new"

    monkeypatch.setattr(provision, "run", run)

    def install(mode):
        calls.clear()
        # Mirror the types passed to install() by the command-line entry point.
        registered = "" if mode == "fresh" else str(root)
        provision.install(str(root), str(common), "commit", digest, registered, str(uv), mode)
        return calls.copy()

    return root, common, install


def test_wizard_defaults_to_update_only_for_existing_installations():
    script = (Path(provision.__file__).parent / "Abogen.iss").read_text()
    assert "Mode := 'fresh'" in script
    assert "Maintenance.SelectedValueIndex := 0" in script
    assert "if Maintenance.SelectedValueIndex = 1 then Mode := 'repair'" in script
    assert "Quote(Uv) + ' ' + Mode" in script
    assert "Abogen\\downloads" not in script.split("[UninstallDelete]")[1].split("[Code]")[0]


def test_code_only_update_preserves_environment_and_runs_checks(machine):
    root, common, install = machine
    assert install("fresh") == ["P08", "P12", "P14", "P15", "P17"]
    marker = common / "Abogen/downloads/uv/download"
    marker.touch()
    package = root / "venv/package"
    previous = package.stat().st_ino
    (root / "app/version").write_text("old")
    assert install("update") == ["P08", "P15", "P17"]
    assert package.stat().st_ino == previous
    assert marker.exists()
    assert provision.check_ports.call_count == 4
    assert not list(root.glob(".previous-*"))


def test_update_replaces_changed_uv_without_rebuilding_packages(machine):
    root, _, install = machine
    install("fresh")
    installed_uv = root / "tools/uv.exe"
    installed_uv.write_bytes(b"v1")  # Same size as the bundled file, different contents.
    assert install("update") == ["P08", "P15", "P17"]
    assert installed_uv.read_bytes() == b"uv"


def test_incremental_package_changes_roll_back_with_source(machine):
    root, _, install = machine
    install("fresh")
    (root / "app/version").write_text("old")
    (root / "venv/package").write_text("old")
    provision.packages_current.return_value = False
    provision.check_ports.side_effect = [None, provision.SetupError("P07-INUSE", "occupied")]
    with pytest.raises(provision.SetupError, match="P07-INUSE"):
        install("update")
    assert (root / "app/version").read_text() == "old"
    assert (root / "venv/package").read_text() == "old"
    provision.check_ports.side_effect = None
    assert install("update") == ["P08", "P14", "P15", "P17"]
    assert (root / "venv/package").read_text() == "installed"


@pytest.mark.parametrize("damage", ["venv/Scripts/pythonw.exe", "tools/python/python312.dll"])
def test_missing_runtime_rebuilt_on_update(machine, damage):
    root, _, install = machine
    install("fresh")
    (root / damage).unlink()
    assert "P12" in install("update")
    assert (root / damage).exists()


def test_repair_rebuilds_with_cache_even_without_manifest(machine):
    root, common, install = machine
    install("fresh")
    (root / "venv/bad-file").touch()
    (root / "installation.json").unlink()
    marker = common / "Abogen/downloads/uv/cached"
    marker.touch()
    with pytest.raises(provision.SetupError, match="P04-MANIFEST"):
        install("update")
    assert "P12" in install("repair")
    assert marker.exists()
    assert not (root / "venv/bad-file").exists()
    assert (root / "installation.json").is_file()


@pytest.mark.parametrize("changes, expected", [([], True), ([{"name": "torch"}], False)])
def test_offline_probe_includes_project_and_windows_requirements(monkeypatch, tmp_path, changes, expected):
    result = subprocess.CompletedProcess([], 0, json.dumps({"dry_run": True, "changes": changes}), "")
    probe = Mock(return_value=result)
    monkeypatch.setattr(subprocess, "run", probe)
    assert provision.packages_current("uv", "python", "cpu", tmp_path) is expected
    args = probe.call_args.args[0]
    assert {"--offline", "--dry-run", "--no-config", "torch==2.11.0+cpu",
            "en-core-web-sm==3.8.0", tmp_path / "pyproject.toml"}.issubset(args)


def test_ffmpeg_valid_pair_or_verified_archive_avoids_download(tmp_path, monkeypatch):
    import static_ffmpeg.run as bundled
    cache, private = tmp_path / "downloads", tmp_path / "bin"
    cache.mkdir()
    archive = cache / "ffmpeg.zip"
    with ZipFile(archive, "w") as z:
        for name in media.EXECUTABLES:
            z.writestr("win32/" + name, name.encode())
    monkeypatch.setattr(media, "ARCHIVE_HASH", hashlib.sha256(archive.read_bytes()).hexdigest())
    monkeypatch.setattr(media, "EXECUTABLES", {n: hashlib.sha256(n.encode()).hexdigest()
                                              for n in media.EXECUTABLES})
    monkeypatch.setattr(bundled, "download_file", Mock(side_effect=AssertionError("unexpected network")), raising=False)
    monkeypatch.setattr(media, "usable", lambda _: True)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("ABOGEN_FFMPEG_DIR", "")
    media.select_ffmpeg(private, install=True, cache=cache)
    (private / "ffmpeg.exe").write_bytes(b"damaged")
    media.select_ffmpeg(private, install=True, cache=cache)
    assert (private / "ffmpeg.exe").read_bytes() == b"ffmpeg.exe"
    archive.unlink()
    media.select_ffmpeg(private, install=True, cache=cache)

from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from zyros import updater


@pytest.fixture
def app(tmp_path, monkeypatch):
    root = tmp_path / "Zyros %TEMP% & 'Şirket' [1]"
    (root / "_internal" / "lib").mkdir(parents=True)
    (root / "Zyros.exe").write_bytes(b"old app")
    (root / "_internal" / "lib" / "runtime.dll").write_bytes(b"old dll")
    (root / "data").mkdir()
    (root / "skills").mkdir()
    (root / "data" / "db").write_bytes(b"user data")
    (root / "skills" / "example.py").write_text("pass")
    (root / ".env").write_text("secret")
    (root / "unins000.exe").write_bytes(b"installer")
    settings = replace(updater.settings, data_dir=root / "data", skills_dir=root / "skills")
    monkeypatch.setattr(updater, "ROOT", root)
    monkeypatch.setattr(updater, "IS_FROZEN", True)
    monkeypatch.setattr(updater, "__version__", "1.2.3")
    monkeypatch.setattr(updater, "settings", settings)
    monkeypatch.setattr(updater.subprocess, "Popen", Mock())
    return root


def _package(tmp_path, kind="zip"):
    if kind == "exe":
        path = tmp_path / "ZyrosSetup-2.0.0.exe"
        path.write_bytes(b"fake setup")
        return path
    path = tmp_path / "Zyros-2.0.0-win-x64.zip"
    with ZipFile(path, "w") as package:
        package.writestr("Zyros.exe", b"new app")
        package.writestr("_internal/lib/runtime.dll", b"new dll")
        package.writestr(".portable", b"")
        package.writestr("data/db", b"unused")
    return path


@pytest.mark.parametrize("kind,portable", [("exe", False), ("zip", True), ("zip", False)])
def test_update_and_rollback_only_package_the_application(app, tmp_path, monkeypatch, kind, portable):
    if portable:
        (app / ".portable").touch()
    assert not updater.rollback_info()["available"]
    package = _package(tmp_path, kind)
    updater.launch_update_installer(package, current_pid=12345)
    launched = updater.subprocess.Popen.call_args
    env = launched.kwargs["env"]
    assert env["ZYROS_UPDATE_PID"] == "12345"
    assert env["ZYROS_UPDATE_ROOT"] == str(app)
    assert env["ZYROS_UPDATE_SETUP"] == (str(package) if kind == "exe" else "")
    assert str(app) not in " ".join(launched.args[0])
    assert not updater.rollback_info()["available"]  # Aynı sürüm hâlâ çalışıyor.
    backup, = app.glob(".zyros-rollback-*.zip")
    with ZipFile(backup) as archive:
        assert set(archive.namelist()) == {"Zyros.exe", "_internal/lib/runtime.dll"}
        assert archive.read("Zyros.exe") == b"old app"

    monkeypatch.setattr(updater, "__version__", "2.0.0")
    (app / "Zyros.exe").write_bytes(b"new app")
    (app / "data" / "db").write_bytes(b"recent changes")
    info = updater.rollback_info()
    assert info["available"] and info["version"] == "1.2.3"
    assert "1.2.3" in updater.rollback_update()
    assert updater.subprocess.Popen.call_count == 2
    env = updater.subprocess.Popen.call_args.kwargs["env"]
    assert not env["ZYROS_UPDATE_SETUP"]
    assert env["ZYROS_UPDATE_OLD"] == str(backup) and backup.is_file()
    stage = Path(env["ZYROS_UPDATE_WORK"]) / "app"
    assert stage.parent.parent == app
    assert (stage / "Zyros.exe").read_bytes() == b"old app"
    assert (stage / "_internal" / "lib" / "runtime.dll").read_bytes() == b"old dll"
    assert (app / "data" / "db").read_bytes() == b"recent changes"
    assert (app / ".portable").exists() == portable
    assert (app / ".env").read_text() == "secret"


def test_tampered_backup_cannot_be_scheduled(app, tmp_path, monkeypatch):
    updater.launch_update_installer(_package(tmp_path))
    monkeypatch.setattr(updater, "__version__", "2.0.0")
    backup, = app.glob(".zyros-rollback-*.zip")
    with ZipFile(backup, "a") as archive:
        archive.writestr("_internal/extra.dll", b"unexpected")
    with pytest.raises(ValueError, match="SHA-256"):
        updater.rollback_update()
    assert updater.subprocess.Popen.call_count == 1


def test_failed_snapshot_preserves_previous_backup_and_app(app, tmp_path, monkeypatch):
    package = _package(tmp_path)
    updater.launch_update_installer(package)
    monkeypatch.setattr(updater, "__version__", "2.0.0")
    monkeypatch.setattr(ZipFile, "write", Mock(side_effect=OSError("full")))
    with pytest.raises(OSError, match="full"):
        updater.launch_update_installer(package)
    assert updater.rollback_info()["version"] == "1.2.3"
    assert updater.subprocess.Popen.call_count == 1
    assert (app / "Zyros.exe").read_bytes() == b"old app"


def test_launch_failure_preserves_last_working_backup(app, tmp_path, monkeypatch):
    package = _package(tmp_path)
    updater.launch_update_installer(package)
    monkeypatch.setattr(updater, "__version__", "2.0.0")
    old, = app.glob(".zyros-rollback-*.zip")
    updater.subprocess.Popen.side_effect = OSError("unavailable")
    with pytest.raises(OSError, match="unavailable"):
        updater.launch_update_installer(package)
    assert old.is_file()
    assert updater.rollback_info()["version"] == "1.2.3"
    work = Path(updater.subprocess.Popen.call_args.kwargs["env"]["ZYROS_UPDATE_WORK"])
    assert not work.exists()


def test_incomplete_or_unsafe_zip_is_not_applied(app, tmp_path):
    package = tmp_path / "bad.zip"
    with ZipFile(package, "w") as archive:
        archive.writestr("Zyros.exe", b"exe")
    with pytest.raises(ValueError):
        updater.launch_update_installer(package)
    with ZipFile(package, "a") as archive:
        archive.writestr("_internal/file", b"dll")
        archive.writestr("../../outside", b"unexpected")
    with pytest.raises(ValueError):
        updater.launch_update_installer(package)
    assert not list(app.glob(".zyros-*"))
    updater.subprocess.Popen.assert_not_called()


def test_portable_mode_and_custom_data_are_preserved(app, tmp_path, monkeypatch):
    (app / ".portable").touch()
    with pytest.raises(ValueError, match="ZIP"):
        updater.launch_update_installer(_package(tmp_path, "exe"))
    monkeypatch.setattr(updater, "settings", replace(updater.settings, skills_dir=app / "_internal" / "custom"))
    with pytest.raises(RuntimeError, match="_internal"):
        updater.launch_update_installer(_package(tmp_path))
    updater.subprocess.Popen.assert_not_called()


def test_source_mode_never_rolls_back(app, tmp_path, monkeypatch):
    monkeypatch.setattr(updater, "IS_FROZEN", False)
    updater.launch_update_installer(_package(tmp_path))
    assert not updater.rollback_info()["available"]
    with pytest.raises(RuntimeError):
        updater.rollback_update()
    updater.subprocess.Popen.assert_not_called()


def test_frozen_download_requires_matching_checksum(app, monkeypatch):
    info = {"download_url": "https://example.invalid/update", "asset_name": "ZyrosSetup-2.0.0.exe"}
    with pytest.raises(ValueError, match="SHA256SUMS"):
        updater.download_update(info)
    with pytest.raises(ValueError, match="Güvensiz"):
        updater.download_update(dict(info, asset_name="../ZyrosSetup.exe"))
    info["sha256_url"] = "https://example.invalid/SHA256SUMS.txt"
    client = Mock()
    client.get.return_value.text = "0" * 64 + " *ZyrosSetup-1.0.0.exe"
    monkeypatch.setattr(updater.httpx.Client, "__enter__", lambda self: client)
    monkeypatch.setattr(updater.downloads, "_stream_to_part", lambda c, u, path, **kw: path.write_bytes(b"payload"))
    with pytest.raises(ValueError, match="SHA-256"):
        updater.download_update(info)
    assert not list((app / "data" / "updates").iterdir())

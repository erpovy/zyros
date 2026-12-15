"""Yetenek mağazası testleri. Yalnızca geçici kullanıcı klasörlerine yazar."""
from __future__ import annotations

import json
import stat
import zipfile
from pathlib import Path

import pytest

from zyros import safety
from zyros.skills import BUILTIN_SKILLS_DIR, SkillManager
from zyros.store import SkillStore
from zyros.tools.registry import Registry


@pytest.fixture
def store(tmp_path):
    skills = SkillManager(tmp_path / "user", Registry(), safety.deny_all, BUILTIN_SKILLS_DIR)
    skills.load_all()
    return SkillStore(skills)


def _zip(tmp_path, *, folder="", code="def run(**kwargs):\n    return 'selam'\n", **fields):
    meta = {"description": "Selam verir.", "parameters": {"type": "object"}, **fields}
    if not folder:
        meta.setdefault("name", "selam")
    path = tmp_path / "paket.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        if folder:
            archive.mkdir(folder)
        prefix = folder + "/" if folder else ""
        archive.writestr(prefix + "meta.json", json.dumps(meta))
        archive.writestr(prefix + "skill.py", code)
    return {"path": str(path)}


def _install(store, payload):
    preview = store.action("preview", payload)
    assert preview["ok"], preview
    result = store.action("install", {"token": preview["preview"]["token"]})
    assert result["ok"], result
    return result


def test_catalog_contains_all_builtins_and_persists_disabled(store):
    items = store.action("list")["items"]
    assert {i["name"] for i in items} == {p.parent.name for p in BUILTIN_SKILLS_DIR.glob("*/meta.json")}
    assert len(items) == 46 and all(i["builtin"] and not i["disabled"] for i in items)
    js = (Path(__file__).resolve().parents[1] / "zyros/hud/store.js").read_text(encoding="utf-8")
    assert all(i["name"] + ":" in js for i in items)
    data = {"name": "hava_durumu"}
    disabled = store.action("disable", data)["items"]
    assert [i["name"] for i in disabled if i["disabled"]] == ["hava_durumu"]
    assert "def run" in store.action("inspect", data)["detail"]["code"]
    assert not store.action("remove", {**data, "version": 3})["ok"]
    assert store.skills.registry.get("skill_hava_durumu") is None
    assert store.action("enable", data)["ok"]
    assert store.skills.registry.get("skill_hava_durumu")


def test_preview_and_install_never_run_package_and_are_bound_to_reviewed_content(store, tmp_path, monkeypatch):
    marker = tmp_path / "executed"
    code = (f"from pathlib import Path\nPath({str(marker)!r}).touch()\n"
            "def run(**kwargs):\n    return 'os.remove(file)'\n")
    monkeypatch.setattr("zyros.skills.run_skill_file", lambda *a, **kw: pytest.fail("Kod çalıştırıldı"))
    package = _zip(tmp_path, folder="selam", code=code, mutating=False, risks=["payment"])
    assert not store.action("install", package)["ok"]
    preview = store.action("preview", package)["preview"]
    assert preview["code"] == code and preview["meta"]["risks"] == ["delete", "payment"]
    assert not store.skills.root.exists()
    _zip(tmp_path, name="baska")
    assert not store.action("install", {"token": "yanlış"})["ok"]
    approved = {"token": preview["token"]}
    assert store.action("install", approved)["ok"]
    assert not store.action("install", approved)["ok"]
    assert store.skills.show_skill("selam") == code
    tool = store.skills.registry.get("skill_selam")
    assert tool.mutating and tool.risks == {"delete", "payment"}
    assert not marker.exists() and not (store.skills.root / "baska").exists()


def test_user_disable_update_rollback_and_redo(store, tmp_path):
    data = {"name": "selam"}
    _install(store, _zip(tmp_path))
    original = store.skills.root / "selam"
    (original / "not.txt").write_text("özel", encoding="utf-8")
    assert store.action("disable", data)["ok"]
    _install(store, _zip(tmp_path, version=2, code="def run(): return 2"))
    assert not store.action("preview", _zip(tmp_path, version=2))["ok"]
    assert not store.action("preview", _zip(tmp_path, version=1))["ok"]
    reloaded = SkillManager(store.skills.root, Registry(), safety.deny_all)
    assert reloaded.load_all() == 0 and not reloaded.list_skills()
    store = SkillStore(reloaded)
    assert store.action("list")["items"][0]["disabled"]
    for version in (1, 2):
        history = store.action("inspect", data)["history"]
        assert [h["version"] for h in history] == [version]
        preview = store.action("rollback", {**data, **history[0]})["preview"]
        assert preview["rollback"] and preview["meta"]["version"] == version
        assert store.action("install", {"token": preview["token"]})["ok"]
        assert reloaded.registry.get("skill_selam") is None
        if version == 1:
            assert (original / "not.txt").read_text(encoding="utf-8") == "özel"
    assert store.action("enable", data)["ok"]
    assert reloaded.registry.get("skill_selam") and reloaded.show_skill("selam").endswith("return 2")
    assert not store.action("remove", {**data, "version": 1})["ok"]
    assert store.action("remove", {**data, "version": 2})["ok"]
    assert not original.exists() and (reloaded.root / ".history/selam-silindi/skill.py").exists()


def test_cancel_or_external_change_blocks_install(store, tmp_path):
    _install(store, _zip(tmp_path))
    update = _zip(tmp_path, version=2)
    token = store.action("preview", update)["preview"]["token"]
    assert store.action("cancel")["ok"]
    assert not store.action("install", {"token": token})["ok"]
    token = store.action("preview", update)["preview"]["token"]
    (store.skills.root / "selam/skill.py").write_text("def run(): return 9", encoding="utf-8")
    assert not store.action("install", {"token": token})["ok"]
    assert store.skills.show_skill("selam").endswith("return 9")


def test_failed_registration_restores_directory_and_registry(store, tmp_path, monkeypatch):
    _install(store, _zip(tmp_path))
    manager = store.skills
    previous = manager.registry.get("skill_selam")
    token = store.action("preview", _zip(tmp_path, version=2))["preview"]["token"]
    register = manager._register

    def fail(*args):
        register(*args)
        raise OSError("test")

    monkeypatch.setattr(manager, "_register", fail)
    assert not store.action("install", {"token": token})["ok"]
    assert manager.registry.get("skill_selam") is previous
    assert store.action("inspect", {"name": "selam"})["detail"]["meta"]["version"] == 1
    assert not list(manager.history_dir().iterdir())


@pytest.mark.parametrize("fields", [
    {"name": "../selam"}, {"name": "aux"}, {"name": "hava_durumu"}, {"folder": "selam", "name": "farkli"},
    {"description": ""}, {"version": 0}, {"version": True}, {"risks": ["unknown"]},
    {"parameters": []}, {"parameters": {"type": "object", "required": ["x"]}},
    {"parameters": {"type": "object", "properties": {"x": 4}}},
    {"code": "def other(): pass"}, {"code": "def run(:"}, {"code": "def run(x): return x"},
    {"code": "def run(): pass\nreturn 5"}, {"code": "# coding: latin-1\ndef run(): pass"},
    {"code": "def run(): pass\n#" + "a" * (512 * 1024)},
])
def test_reject_bad_packages(store, tmp_path, fields):
    assert not store.action("preview", _zip(tmp_path, **fields))["ok"]
    assert not store.skills.root.exists()


@pytest.mark.parametrize("entry", ["../outside", "/skill.py", "C:/skill.py", "x\\skill.py", "helper.py", "meta.json"])
def test_reject_extra_zip_entries(store, tmp_path, entry):
    package = _zip(tmp_path)
    with zipfile.ZipFile(package["path"], "a") as archive:
        if entry == "meta.json":
            with pytest.warns(UserWarning):
                archive.writestr(entry, "other")
        else:
            archive.writestr(entry, "other")
    assert not store.action("preview", package)["ok"]
    assert not store.skills.root.exists()


def test_reject_link_and_invalid_revision(store, tmp_path):
    link = zipfile.ZipInfo("skill.py")
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    path = tmp_path / "link.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(link, "def run(): pass")
        archive.writestr("meta.json", '{"name":"selam","description":"x","parameters":{"type":"object"}}')
    assert not store.action("preview", {"path": str(path)})["ok"]
    assert not store.action("rollback", {"name": "selam", "revision": "../selam-v1"})["ok"]
    assert not store.action("rollback", {"name": "selam", "revision": "baska-v1"})["ok"]
    assert not store.action("inspect", {"name": "../escape"})["ok"]

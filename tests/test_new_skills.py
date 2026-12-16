"""Sürüm 1.2 yetenekleri. Cihaz, ağ ve komut satırı bağımlılıkları taklit edilir."""
import importlib.util
import inspect
import json
from pathlib import Path
import re
import socket
import struct
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock
import wave
from zipfile import ZipFile

import httpx
from lxml import etree
from openpyxl import load_workbook
from PIL import Image
import pytest

from zyros.permissions import READ_ACTIONS
from zyros.skills import BUILTIN_SKILLS_DIR, run_skill_file


def _skill(name):
    spec = importlib.util.spec_from_file_location(name, BUILTIN_SKILLS_DIR / name / "skill.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setenv("ZYROS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: pytest.fail("Gerçek ağ bağlantısı"))
    monkeypatch.setattr(socket.socket, "connect", lambda *a, **kw: pytest.fail("Gerçek ağ bağlantısı"))


def test_schemas_match_functions_and_policy():
    for key, reads in READ_ACTIONS.items():
        name = key.removeprefix("skill_")
        meta = json.loads((BUILTIN_SKILLS_DIR / name / "meta.json").read_text(encoding="utf-8"))
        params = meta["parameters"]
        props = params["properties"]
        assert "action" in params["required"], name
        assert props.keys() == inspect.signature(_skill(name).run).parameters.keys(), name
        actions = set(props["action"]["enum"])
        assert reads <= actions and meta["mutating"] == bool(actions - reads), name


def test_excel_roundtrip_and_formula_safety(tmp_path):
    skill = _skill("excel_islem")
    src, edited, formula, chart = (str(tmp_path / f"{i}.xlsx") for i in range(4))
    rows = [["Ürün", "Adet"], ["=1+1", 8], ["Çay", 2]]
    assert "kaydedildi" in skill.run("create", destination=src, rows=rows)
    assert load_workbook(src).active["A2"].data_type == "s"
    assert "ortalama 5" in skill.run("analyze", src)
    assert "kaydedildi" in skill.run("edit", src, edited, cells={"B3": 4})
    assert load_workbook(edited).active["B3"].value == 4
    assert load_workbook(src).active["B3"].value == 2
    assert skill.run("formula", edited, formula, cells={"B4": '=WEBSERVICE("https://invalid")'}).startswith("HATA:")
    assert not Path(formula).exists()
    assert "kaydedildi" in skill.run("formula", edited, formula, cells={"B4": "=SUM(B2:B3)"})
    assert load_workbook(formula).active["B4"].data_type == "f"
    assert "kaydedildi" in skill.run("chart", formula, chart, area="A1:B3", chart="line")
    with ZipFile(chart) as package:
        assert b"lineChart" in package.read("xl/charts/chart1.xml")
    assert skill.run("create", destination=chart, rows=rows).startswith("HATA:")
    merged = load_workbook(src)
    merged.active.merge_cells("A1:B1")
    merged.save(src)
    assert "B •" in skill.run("analyze", src)


def test_word_format_preserves_text_and_package(tmp_path):
    skill = _skill("word_belge")
    src, out = str(tmp_path / "ilk.docx"), str(tmp_path / "son.docx")
    assert "kaydedildi" in skill.run("create", src, text="A & B\nİkinci satır", title="Rapor")
    with ZipFile(src, "a") as zf:
        zf.writestr("word/media/image1.png", b"unmodified")
    assert skill.run("format", src, path=src, size=15).startswith("HATA:")
    assert "kaydedildi" in skill.run("format", out, path=src, size=15, bold=True, color="123456")
    with ZipFile(out) as zf:
        assert zf.read("word/media/image1.png") == b"unmodified"
        doc = etree.fromstring(zf.read("word/document.xml"))
        w = doc.nsmap["w"]
        assert doc.xpath("//w:t/text()", namespaces={"w": w}) == ["Rapor", "A & B", "İkinci satır"]
        assert doc.xpath("//w:sz/@w:val", namespaces={"w": w}) == ["30"] * 3
        assert doc.xpath("//w:color/@w:val", namespaces={"w": w}) == ["123456"] * 3


def test_email_draft_preview_and_read_only_imap(tmp_path, monkeypatch):
    skill = _skill("eposta_asistan")
    draft = tmp_path / "taslak.eml"
    assert "gönderilmedi" in skill.run("draft", subject="Yeni öneri", body="Bir. İki. Üç.", destination=str(draft))
    assert b"X-Unsent: 1" in draft.read_bytes()
    assert "Yeni öneri\nBir. İki." in skill.run("inbox", str(draft))
    assert "Üç." not in skill.run("inbox", str(draft))
    box = MagicMock()
    box.select.return_value = ("OK", [b"2"])
    box.fetch.return_value = ("OK", [(None, draft.read_bytes())])
    client = MagicMock()
    client.__enter__.return_value = box
    monkeypatch.setattr(skill.imaplib, "IMAP4_SSL", lambda *a, **kw: client)
    for key in ("HOST", "USER", "PASSWORD"):
        monkeypatch.setenv("ZYROS_IMAP_" + key, "test")
    assert "Yeni öneri" in skill.run("inbox", limit=1)
    box.select.assert_called_once_with("INBOX", readonly=True)
    box.fetch.assert_called_once_with("2", "(BODY.PEEK[]<0.65536>)")


def test_meeting_consent_wav_transcription_and_tasks(tmp_path, monkeypatch):
    skill = _skill("toplanti_asistan")
    dest = tmp_path / "test.wav"
    recorded = []

    def rec(frames, **kw):
        recorded.append(frames)
        return SimpleNamespace(tobytes=lambda: bytes(frames * 2))

    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(rec=rec))
    assert skill.run("record", seconds=1, destination=str(dest)).startswith("HATA:")
    assert skill.run("record", seconds=121, consent=True, destination=str(dest)).startswith("HATA:")
    assert not recorded and not dest.exists()
    assert "kaydedildi" in skill.run("record", seconds=1, consent=True, destination=str(dest))
    with wave.open(str(dest)) as wav:
        assert wav.getnframes() == wav.getframerate() == 16000

    def model(path, **kw):
        assert kw["local_files_only"] is True
        return SimpleNamespace(transcribe=lambda *a, **k: ([SimpleNamespace(text="Merhaba. Ece raporu hazırlayacak.")], None))

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=model))
    monkeypatch.setattr(skill, "_model_dir", lambda: tmp_path)
    result = skill.run("transcribe", path=str(dest))
    assert "Döküm\nMerhaba." in result and "- Ece raporu hazırlayacak." in result
    assert "Merhaba" not in skill.run("tasks", text="Merhaba. Görev: Raporu paylaş.")


def test_git_staged_commit_push_release_and_invalid_tag(tmp_path, monkeypatch):
    skill = _skill("github_proje")
    (tmp_path / ".git").mkdir()
    calls = []

    def launch(args, **kw):
        assert kw["cwd"] == tmp_path and not kw.get("shell")
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr(skill.shutil, "which", lambda name: name)
    monkeypatch.setattr(skill.subprocess, "run", launch)
    assert skill.run("status", str(tmp_path)) == "ok"
    assert "--no-optional-locks" in calls[-1]
    assert skill.run("commit", str(tmp_path), message="A & B") == "ok"
    assert calls[-1] == ["git", "commit", "-m", "A & B"]
    assert skill.run("push", str(tmp_path)) == "ok"
    assert calls[-1] == ["git", "push", "origin", "HEAD"]
    assert skill.run("release", str(tmp_path), tag="--repo").startswith("HATA:")
    assert len(calls) == 3
    assert skill.run("release", str(tmp_path), tag="v1.2.0") == "ok"
    assert calls[-1][:5] == ["gh", "release", "create", "v1.2.0", "--verify-tag"]


def test_code_static_analysis_and_traceback(tmp_path):
    skill = _skill("kod_incele")
    marker = tmp_path / "never"
    (tmp_path / "test.py").write_text(f"open({str(marker)!r}, 'w')\ndef f(items=[]): pass", encoding="utf-8")
    (tmp_path / "index.ts").write_text("const a = 42", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "broken.py").write_text("def :")
    result = skill.run("analyze", str(tmp_path))
    assert "Python • 1 dosya" in result and "TypeScript" in result and "test.py:2" in result
    assert not marker.exists()
    assert "SyntaxError" in skill.run("analyze", code="def f(")
    result = skill.run("explain", error='File "app.py", line 42\nKeyError: missing')
    assert "app.py:42" in result and "Sözlükte" in result


def test_webdriver_loopback_read_open_fill_and_no_submit(monkeypatch):
    skill = _skill("tarayici_asistan")
    site = "https://example.org/"
    monkeypatch.setenv("ZYROS_WEBDRIVER_SESSION", "abc")
    monkeypatch.setenv("ZYROS_WEBDRIVER_URL", "http://example.org:9515")
    assert skill.run("tabs").startswith("HATA:")
    monkeypatch.setenv("ZYROS_WEBDRIVER_URL", "http://127.0.0.1:9515")
    assert skill.run("open", url="file:///test").startswith("HATA:")
    calls = []
    replies = {
        "url": site, "title": "Örnek", "window/handles": ["A", "B"], "window": "A",
        "elements": [{skill.ELEMENT: "test"}], "element/test/text": "Görünen içerik",
        "element/test/name": "input", "element/test/property/type": "password",
        "element/test/enabled": True, "element/test/property/readOnly": False,
        "element/test/property/value": "", "element/test/value": None,
    }

    def handler(request):
        assert request.url.host == "127.0.0.1"
        route = request.url.path.removeprefix("/session/abc/")
        calls.append((route, json.loads(request.content) if request.content else None))
        if route == "element/test/value":
            replies["element/test/property/value"] = json.loads(request.content)["text"]
        return httpx.Response(200, json={"value": replies[route]})

    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(handler), **kw))
    assert "Örnek" in skill.run("tabs")
    assert "Görünen içerik" in skill.run("research")
    assert "açıldı" in skill.run("open", url=site)
    assert calls[-2:] == [("url", {"url": site}), ("url", None)]
    assert skill.run("fill", url=site, selector="#test", text="ok").startswith("HATA:")
    replies["element/test/property/type"] = "text"
    assert skill.run("fill", url=site, selector="#test", text="ok\ue007").startswith("HATA:")
    assert skill.run("fill", url=site + "other", selector="#test", text="ok").startswith("HATA:")
    assert "gönderilmedi" in skill.run("fill", url=site, selector="#test", text="ok")
    assert [body for route, body in calls if route == "element/test/value"] == [{"text": "ok"}]
    assert not any("submit" in route for route, _ in calls)


def test_snapshot_versions_and_restore(tmp_path, monkeypatch):
    skill = _skill("akilli_yedek")
    fixed = skill.datetime.now()
    monkeypatch.setattr(skill, "datetime", SimpleNamespace(now=lambda: fixed))
    root, output = tmp_path / "notlar", tmp_path / "yedek"
    root.mkdir()
    (root / "empty").mkdir()
    data = root / "not.txt"
    data.write_bytes(b"first")
    assert skill.run("backup", str(root), str(root / "bad")).startswith("HATA:")
    assert "Önizleme" in skill.run("preview", str(root), str(output))
    assert not output.exists()
    assert "Yeni yedek" in skill.run("backup", str(root), str(output))
    archive = next(output.glob("*.zip"))
    assert str(archive) in skill.run("list", destination=str(output))
    assert "değişmedi" in skill.run("backup", str(root), str(output))
    data.write_bytes(b"later")
    assert "Yeni yedek" in skill.run("backup", str(root), str(output))
    assert len(list(output.glob("*.zip"))) == 2
    assert skill.run("restore", str(archive), str(root)).startswith("HATA:")
    assert data.read_bytes() == b"later"
    restored = tmp_path / "restored"
    assert "Geri yüklendi" in skill.run("restore", str(archive), str(restored))
    assert (restored / "not.txt").read_bytes() == b"first"
    assert (restored / "empty").is_dir()
    broken = max(output.glob("*.zip"))
    broken.write_bytes(b"broken")
    assert "Yeni yedek" in skill.run("backup", str(root), str(output))
    assert broken.read_bytes() == b"broken"


@pytest.mark.parametrize("member", ["../outside", "C:/test", "bad:ads", "sub/../test", r"..\test", "/abs"])
def test_restore_rejects_unsafe_members(tmp_path, member):
    archive, out = tmp_path / "bad.zip", tmp_path / "out"
    with ZipFile(archive, "w") as package:
        package.writestr("ok.txt", b"ok")
        package.writestr(member, b"bad")
    assert _skill("akilli_yedek").run("restore", str(archive), str(out)).startswith("HATA:")
    assert not out.exists()


def test_duplicate_preview_required_restore_and_conflict(tmp_path):
    skill = _skill("kopya_dosya")
    first, second = tmp_path / "a.txt", tmp_path / "b.txt"
    first.write_bytes(b"duplicate")
    second.write_bytes(b"duplicate")
    preview = skill.run("preview", str(tmp_path))
    token = re.search(r"token ([a-f0-9]{16})", preview).group(1)
    assert "a.txt" in preview and "b.txt" in preview and second.exists()
    assert skill.run("clean", str(tmp_path), "wrong").startswith("HATA:")
    assert "ayrıldı" in skill.run("clean", str(tmp_path), token)
    assert first.exists() and not second.exists()
    second.write_bytes(b"new")
    assert skill.run("restore", str(tmp_path), token).startswith("HATA:")
    assert second.read_bytes() == b"new"
    second.rename(tmp_path / "new.txt")
    assert "geri yüklendi" in skill.run("restore", str(tmp_path), token)
    assert second.read_bytes() == first.read_bytes() == b"duplicate"


def test_media_conversion_cut_compress_and_existing_target(tmp_path, monkeypatch):
    skill = _skill("medya_donustur")
    src = tmp_path / "test & 1.mp4"
    src.write_bytes(b"source")
    commands = []

    def launch(args, **kw):
        assert not kw.get("shell")
        assert args[args.index("-i") + 1] == str(src)
        assert "-n" in args and "-nostdin" in args
        commands.append(args)
        Path(args[-1]).write_bytes(b"result")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(skill.shutil, "which", lambda name: name)
    monkeypatch.setattr(skill.subprocess, "run", launch)
    wav, clip, small = tmp_path / "sound.wav", tmp_path / "clip.mp4", tmp_path / "small.mp4"
    assert "kaydedildi" in skill.run("convert", str(src), str(wav))
    assert wav.read_bytes() == b"result" and "-vn" in commands[-1]
    assert skill.run("convert", str(src), str(wav)).startswith("HATA:")
    assert skill.run("cut", str(src), str(clip), start=-1, duration=1).startswith("HATA:")
    assert "kaydedildi" in skill.run("cut", str(src), str(clip), start=1.5, duration=2)
    assert commands[-1][-5:-1] == ["-ss", "1.5", "-t", "2"]
    assert "kaydedildi" in skill.run("compress", str(src), str(small))
    assert len(commands) == 3 and "libx264" in commands[-1]


def test_embedded_media_without_ffmpeg_cli(tmp_path, monkeypatch):
    import av
    import numpy as np
    import wave
    skill = _skill("medya_donustur")
    monkeypatch.setattr(skill.shutil, "which", lambda name: None)
    src = tmp_path / "konuşma.wav"
    with wave.open(str(src), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        wav.writeframes(np.arange(16000, dtype=np.int16).tobytes())
    for ext in ("mp3", "m4a", "ogg", "flac", "wav"):
        out = tmp_path / ("ses." + ext)
        result = skill.run("cut", str(src), str(out), start=.155, duration=.57)
        assert "kaydedildi" in result, result
        with av.open(str(out)) as check:
            assert abs(sum(f.samples / f.sample_rate for f in check.decode(audio=0)) - .57) < .05
    clip = tmp_path / "sample.mp4"
    with av.open(str(clip), "w") as mux:
        video = mux.add_stream("libx264", rate=10)
        video.width, video.height = 64, 64
        for i in range(10):
            frame = av.VideoFrame.from_ndarray(np.full((64, 64, 3), i * 10, dtype=np.uint8), format="rgb24")
            mux.mux(video.encode(frame))
        mux.mux(video.encode(None))
    for ext in ("mp4", "mkv", "webm"):
        out = tmp_path / ("video." + ext)
        result = skill.run("compress" if ext == "mp4" else "cut", str(clip), str(out), start=.3, duration=.4)
        assert "kaydedildi" in result, result
        with av.open(str(out)) as check:
            assert len(list(check.decode(video=0))) == (10 if ext == "mp4" else 4)


def test_network_quality_uses_local_counters(monkeypatch):
    skill = _skill("ag_tanilama")
    adapters = {"Eth": SimpleNamespace(isup=True, speed=100)}
    addresses = {"Eth": [SimpleNamespace(address="192.0.2.1", family=socket.AF_INET)]}
    samples = iter([{"Eth": SimpleNamespace(bytes_recv=i * 1_000_000, bytes_sent=i * 250_000,
                                            errin=i, errout=0, dropin=0, dropout=i * 2)} for i in [1, 2]])
    times = iter([0, 2])
    monkeypatch.setattr(skill, "time", SimpleNamespace(monotonic=lambda: next(times), sleep=lambda s: None))
    monkeypatch.setattr(skill.psutil, "net_if_stats", lambda: adapters)
    monkeypatch.setattr(skill.psutil, "net_if_addrs", lambda: addresses)
    monkeypatch.setattr(skill.psutil, "net_io_counters", lambda pernic: next(samples))
    assert "192.0.2.1" in skill.run("status")
    result = skill.run("quality", interface="eth", seconds=2)
    assert "4.00 Mbps" in result and "1.00 Mbps" in result and "hata 1, düşen paket 2" in result


def test_home_assistant_device_allowlist(monkeypatch):
    skill = _skill("akilli_ev")
    monkeypatch.setenv("ZYROS_HA_URL", "http://localhost:8123")
    monkeypatch.setenv("ZYROS_HA_TOKEN", "test-key")
    calls = []

    def handler(request):
        assert request.headers["Authorization"] == "Bearer test-key"
        calls.append((request.url.path, json.loads(request.content) if request.content else None))
        return httpx.Response(200, json={"entity_id": "light.salon", "state": "on"})

    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(handler), **kw))
    assert skill.run("off", entity_id="lock.front_door").startswith("HATA:")
    assert skill.run("on", entity_id="light.salon/other").startswith("HATA:")
    assert not calls
    assert "light.salon • on" in skill.run("status", entity_id="light.salon")
    for action in ("on", "off"):
        assert "kabul edildi" in skill.run(action, entity_id="light.salon")
        assert calls[-1] == (f"/api/services/light/turn_{action}", {"entity_id": "light.salon"})


def test_screen_ocr_read_is_local_translate_sends_text_only(tmp_path, monkeypatch):
    skill = _skill("ekran_ceviri")
    image = tmp_path / "text.png"
    Image.new("RGB", (32, 16)).save(image)
    monkeypatch.setattr(skill.ImageGrab, "grab", lambda **kw: pytest.fail("Gerçek ekran yakalama"))
    monkeypatch.setattr(skill, "_read", lambda img: "Hello")
    calls = []

    def translate(url, params, **kw):
        calls.append((url, params))
        return httpx.Response(200, request=httpx.Request("GET", url), json=[[["Merhaba", "Hello"]], None, "en"])

    monkeypatch.setattr(httpx, "get", translate)
    assert skill.run("read", path=str(image)) == "Hello"
    assert skill.run("translate", x=0, y=0, width=10).startswith("HATA:")
    assert not calls
    assert "Merhaba" in skill.run("translate", path=str(image))
    assert len(calls) == 1 and calls[0][1]["q"] == "Hello"
    assert "translate.googleapis.com" in calls[0][0]


def test_game_priority_restore_and_pid_reuse(tmp_path, monkeypatch):
    skill = _skill("oyun_modu")
    priorities = [32]
    start = [10.5]

    def nice(value=None):
        if value is not None:
            priorities.append(value)
        return priorities[-1]

    game = SimpleNamespace(pid=33, name=lambda: "test.exe", username=lambda: "test", nice=nice,
                           create_time=lambda: start[0], memory_info=lambda: SimpleNamespace(rss=1024**2))
    own = SimpleNamespace(pid=66, ppid=lambda: 55, username=lambda: "test")
    fake = SimpleNamespace(
        Process=lambda pid=None: game if pid else own, Error=skill.psutil.Error,
        cpu_percent=lambda interval: 20, virtual_memory=lambda: SimpleNamespace(percent=40),
        NORMAL_PRIORITY_CLASS=32, IDLE_PRIORITY_CLASS=64,
        BELOW_NORMAL_PRIORITY_CLASS=16384, ABOVE_NORMAL_PRIORITY_CLASS=32768,
    )
    monkeypatch.setattr(skill, "psutil", fake)
    assert "test.exe" in skill.run("status", pid=33)
    assert skill.run("boost", pid=0).startswith("HATA:")
    assert "normal üstü" in skill.run("boost", pid=33)
    assert skill.run("boost", pid=33).startswith("HATA:")
    start[0] += 2
    assert skill.run("restore", pid=33).startswith("HATA:")
    start[0] -= 2
    assert "önceki önceliğine" in skill.run("restore", pid=33)
    assert priorities == [32, 32768, 32]
    assert not list(tmp_path.glob("oyun-*.json"))


def test_stl_binary_ascii_and_printer_read_only(tmp_path, monkeypatch):
    skill = _skill("model_3d")
    binary, ascii_file = tmp_path / "binary.stl", tmp_path / "ascii.stl"
    binary.write_bytes(bytes(80) + struct.pack("<I12fH", 1, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0))
    ascii_file.write_bytes(b"solid s\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\n"
                           b"vertex 0 1 0\nendloop\nendfacet\nendsolid s\n")
    for file in (binary, ascii_file):
        result = skill.run("analyze", str(file))
        assert "1 üçgen" in result and "alan 0.500" in result
    monkeypatch.setenv("ZYROS_OCTOPRINT_URL", "http://localhost:5000")
    monkeypatch.setenv("ZYROS_OCTOPRINT_KEY", "test-key")

    def status(url, headers, **kw):
        assert url == "http://localhost:5000/api/job" and headers["X-Api-Key"] == "test-key"
        return httpx.Response(200, request=httpx.Request("GET", url), json={
            "progress": {"completion": 50, "printTimeLeft": 120}, "state": "Printing",
            "job": {"file": {"name": "test.gcode"}},
        })

    monkeypatch.setattr(httpx, "get", status)
    result = skill.run("status")
    assert "Printing" in result and "%50" in result and "120 sn" in result and "test-key" not in result


def test_isolated_runner_requires_action_and_handles_turkish_text():
    path = BUILTIN_SKILLS_DIR / "toplanti_asistan" / "skill.py"
    ok, output = run_skill_file(path, {"action": "tasks", "text": "Anıl ölçüm yapacak."})
    assert ok and "Anıl ölçüm yapacak." in output
    ok, output = run_skill_file(path, {})
    assert ok and output.startswith("HATA:")

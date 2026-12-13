"""Yerel LLM (.gguf + mmproj), llama-server ve Whisper ASR modelleri için tek tıkla indirici."""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Callable

import httpx

from zyros import prefs
from zyros.config import settings

log = logging.getLogger(__name__)

LLAMA_RELEASES_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=8"
LLAMA_RELEASE_API = LLAMA_RELEASES_API
CHUNK_BYTES = 262_144

LOCAL_MODEL_CATALOG: dict[str, dict[str, Any]] = {
    "gemma4_e4b": {
        "id": "gemma4_e4b",
        "label": "Gemma 4 E4B (Hızlı · Görsel)",
        "files": [
            (
                "gemma-4-E4B-it-Q4_K_M.gguf",
                "https://huggingface.co/unsloth/gemma-4-E4B-it-GGUF/resolve/main/gemma-4-E4B-it-Q4_K_M.gguf",
                True,
            ),
            (
                "mmproj-gemma-4-E4B-it-Q8_0.gguf",
                "https://huggingface.co/ggml-org/gemma-4-E4B-it-GGUF/resolve/main/mmproj-gemma-4-E4B-it-Q8_0.gguf",
                False,
            ),
        ],
    },
    "gemma4_12b": {
        "id": "gemma4_12b",
        "label": "Gemma 4 12B (Akıllı)",
        "files": [
            (
                "gemma-4-12b-it-Q4_0.gguf",
                "https://huggingface.co/unsloth/gemma-4-12b-it-GGUF/resolve/main/gemma-4-12b-it-Q4_0.gguf",
                True,
            ),
        ],
    },
}

ASR_MODEL_CATALOG: dict[str, dict[str, Any]] = {
    "whisper_small": {
        "id": "whisper_small",
        "label": "Whisper Small (TR)",
        "subdir": "whisper-small",
        "base_url": "https://huggingface.co/Systran/faster-whisper-small/resolve/main",
        "files": [
            ("config.json", True),
            ("tokenizer.json", True),
            ("vocabulary.txt", False),
            ("model.bin", True),
        ],
    },
    "whisper_turbo": {
        "id": "whisper_turbo",
        "label": "Whisper Large-v3-Turbo",
        "subdir": "large-v3-turbo",
        "base_url": "https://huggingface.co/deepdml/faster-whisper-large-v3-turbo-ct2/resolve/main",
        "files": [
            ("config.json", True),
            ("preprocessor_config.json", False),
            ("tokenizer.json", True),
            ("vocabulary.json", False),
            ("model.bin", True),
        ],
    },
}


class DownloadCancelled(RuntimeError):
    """Kullanıcı indirmeyi iptal ettiğinde fırlatılır."""


def _anchor_writable(path: Path) -> bool:
    if path.exists():
        return True
    return bool(path.anchor and Path(path.anchor).is_dir())


def default_model_install_dir() -> Path:
    """Yeni indirilen GGUF modelleri için yazılabilir klasörü döndürür."""
    for folder in settings.model_dirs:
        if _anchor_writable(folder):
            return folder
    return settings.data_dir / "models" / "llm"


def default_llama_server_dir() -> Path:
    """llama-server.exe kurulum klasörünü döndürür."""
    parent = settings.llama_server.parent
    if _anchor_writable(parent):
        return parent
    return settings.data_dir / "bin" / "llama.cpp"


def default_asr_install_dir() -> Path:
    """Yeni indirilen Whisper modelleri için kök klasörü döndürür."""
    if _anchor_writable(settings.asr_dir):
        return settings.asr_dir.parent / "asr-profiles"
    return settings.data_dir / "models" / "asr"


def _fmt_size(num_bytes: int) -> str:
    mb = num_bytes / (1024 * 1024)
    if mb >= 1024:
        return f"{mb / 1024:.2f} GB"
    return f"{mb:.1f} MB"


def _stream_to_part(
    client: httpx.Client,
    url: str,
    dest_part: Path,
    on_bytes: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
    allow_resume: bool = True,
    expect_binary: bool = True,
) -> None:
    """URL'yi devam ettirilebilir biçimde .part dosyasına indirir."""
    if cancel_event and cancel_event.is_set():
        raise DownloadCancelled("İndirme iptal edildi.")

    existing = dest_part.stat().st_size if (allow_resume and dest_part.is_file()) else 0
    headers = {"Range": f"bytes={existing}-"} if existing > 0 else {}
    restart_fresh = False

    with client.stream("GET", url, headers=headers) as resp:
        if resp.status_code == 416 and existing > 0:
            restart_fresh = True
        else:
            resp.raise_for_status()
            resuming = resp.status_code == 206 and existing > 0
            offset = existing if resuming else 0
            raw_len = int(resp.headers.get("content-length") or 0)
            total = (offset + raw_len) if raw_len > 0 else 0
            done = offset
            mode = "ab" if resuming else "wb"
            if on_bytes and total > 0:
                on_bytes(done, total)

            with dest_part.open(mode) as fh:
                for chunk in resp.iter_bytes(chunk_size=CHUNK_BYTES):
                    if cancel_event and cancel_event.is_set():
                        raise DownloadCancelled("İndirme iptal edildi.")
                    if not chunk:
                        continue
                    fh.write(chunk)
                    done += len(chunk)
                    if on_bytes:
                        on_bytes(done, total)

    if restart_fresh:
        dest_part.unlink(missing_ok=True)
        _stream_to_part(
            client, url, dest_part, on_bytes=on_bytes,
            cancel_event=cancel_event, allow_resume=False, expect_binary=expect_binary,
        )
        return

    if not dest_part.is_file() or dest_part.stat().st_size == 0:
        dest_part.unlink(missing_ok=True)
        raise ValueError("İndirilen dosya boş.")

    if expect_binary:
        with dest_part.open("rb") as fh:
            head = fh.read(32).lstrip()
        if head.startswith(b"<"):
            dest_part.unlink(missing_ok=True)
            raise ValueError("Geçersiz dosya (HTML hata sayfası alındı).")


def select_llama_assets(assets: list[dict[str, Any]], has_nvidia: bool) -> list[dict[str, Any]]:
    """GitHub llama.cpp sürümünden donanıma uygun Windows x64 ZIP paketlerini seçer."""
    zip_assets = [a for a in assets if str(a.get("name") or "").lower().endswith(".zip")]

    def _find(pattern: str) -> dict[str, Any] | None:
        rx = re.compile(pattern, re.I)
        return next((a for a in zip_assets if rx.search(str(a.get("name") or ""))), None)

    if has_nvidia:
        main = _find(r"^llama-.*-bin-win-cuda-12\.4-x64\.zip$") or _find(r"^llama-.*-bin-win-cuda-[^-]+-x64\.zip$")
        if main:
            m = re.search(r"cuda-([0-9.]+)-x64\.zip$", str(main["name"]), re.I)
            cudart = None
            if m:
                ver = re.escape(m.group(1))
                cudart = _find(rf"^cudart-llama-bin-win-cuda-{ver}-x64\.zip$")
            if cudart is None:
                cudart = _find(r"^cudart-llama-bin-win-cuda-.*-x64\.zip$")
            return [main, cudart] if cudart else [main]

    vulkan = _find(r"^llama-.*-bin-win-vulkan-x64\.zip$")
    if vulkan:
        return [vulkan]
    cpu = _find(r"^llama-.*-bin-win-cpu-x64\.zip$")
    if cpu:
        return [cpu]
    raise RuntimeError("Uygun Windows llama-server paketi bulunamadı.")


def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    """ZIP içeriğini zip-slip korumasıyla hedef klasöre çıkarır."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    root_resolved = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        members = [m for m in zf.infolist() if m.filename and not m.is_dir()]
        if not members:
            raise ValueError(f"Arşiv boş: {zip_path.name}")

        for member in members:
            raw_parts = Path(member.filename).parts
            if not raw_parts or raw_parts[0] in ("/", "\\") or any(p in ("..", "") or ":" in p for p in raw_parts):
                raise ValueError(f"Güvensiz arşiv yolu: {member.filename}")

        top_parts = {Path(m.filename).parts[0] for m in members if Path(m.filename).parts}
        has_single_root = len(top_parts) == 1 and all(len(Path(m.filename).parts) > 1 for m in members)

        for member in members:
            parts = Path(member.filename).parts
            rel_parts = parts[1:] if has_single_root else parts
            target = (dest_dir.joinpath(*rel_parts)).resolve()
            if os.path.commonpath([str(root_resolved), str(target)]) != str(root_resolved):
                raise ValueError(f"Hedef klasör dışına çıkılamaz: {member.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                with zf.open(member, "r") as src, target.open("wb") as dst:
                    while True:
                        buf = src.read(CHUNK_BYTES)
                        if not buf:
                            break
                        dst.write(buf)
            except PermissionError as exc:
                raise RuntimeError(
                    "Hedef dosya kullanımda (llama-server çalışıyor olabilir); işlemi durdurup tekrar dene."
                ) from exc


def download_llama_server(
    target_dir: Path | None = None,
    on_progress: Callable[[int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Son llama.cpp Windows sürümünü indirip kurar ve llama-server.exe yolunu döndürür."""
    from zyros.brain.local import _gpu_vram_gb

    dest_dir = target_dir or default_llama_server_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)

    def notify(pct: int, detail: str) -> None:
        if on_progress:
            on_progress(pct, detail)

    notify(2, "llama.cpp son sürümü sorgulanıyor…")
    timeout = httpx.Timeout(connect=15.0, read=120.0, write=30.0, pool=15.0)
    temp_parts: list[Path] = []
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout, headers={"User-Agent": "Zyros"}) as client:
            meta_resp = client.get(LLAMA_RELEASES_API)
            meta_resp.raise_for_status()
            payload = meta_resp.json()
            releases = payload if isinstance(payload, list) else [payload]
            has_nvidia = _gpu_vram_gb() is not None
            selected: list[dict[str, Any]] = []
            for rel in releases:
                if not isinstance(rel, dict):
                    continue
                try:
                    selected = select_llama_assets(rel.get("assets") or [], has_nvidia=has_nvidia)
                    break
                except RuntimeError:
                    continue
            if not selected:
                raise RuntimeError("Uygun Windows llama-server paketi bulunamadı.")

            total_assets = len(selected)
            for idx, asset in enumerate(selected):
                if cancel_event and cancel_event.is_set():
                    raise DownloadCancelled("İndirme iptal edildi.")
                name = str(asset["name"])
                url = str(asset["browser_download_url"])
                zip_part = dest_dir / (name + ".part")
                temp_parts.append(zip_part)
                base_pct = 5 + int((idx / total_assets) * 80)
                span_pct = max(10, int(80 / total_assets))
                last_pct = base_pct
                last_emit = 0.0

                def on_bytes(done: int, total: int, _name=name, _base=base_pct, _span=span_pct) -> None:
                    nonlocal last_pct, last_emit
                    now = time.monotonic()
                    if total > 0:
                        pct = min(_base + _span, _base + int((done / total) * _span))
                        detail = f"{_name} ({_fmt_size(done)} / {_fmt_size(total)})"
                    else:
                        pct = min(_base + _span - 2, last_pct + 1)
                        detail = f"{_name} ({_fmt_size(done)})"
                    if pct >= last_pct + 2 or (now - last_emit) >= 0.2:
                        last_pct = pct
                        last_emit = now
                        notify(pct, detail)

                notify(base_pct, f"{name} indiriliyor…")
                _stream_to_part(
                    client, url, zip_part,
                    on_bytes=on_bytes, cancel_event=cancel_event, allow_resume=False, expect_binary=True,
                )
                notify(min(94, base_pct + span_pct), f"{name} arşivden çıkarılıyor…")
                _safe_extract_zip(zip_part, dest_dir)
                zip_part.unlink(missing_ok=True)
    finally:
        for part in temp_parts:
            part.unlink(missing_ok=True)

    exe_path = dest_dir / "llama-server.exe"
    if not exe_path.is_file():
        found = next(dest_dir.rglob("llama-server.exe"), None)
        if not found:
            raise RuntimeError("Arşivden llama-server.exe çıkarılamadı.")
        exe_path = found

    prefs.save(llama_server=str(exe_path))
    notify(100, "llama-server kurulumu tamamlandı.")
    return exe_path


def download_local_model(
    model_id: str = "gemma4_e4b",
    target_dir: Path | None = None,
    on_progress: Callable[[int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Seçilen GGUF modelini (ve varsa mmproj dosyasını) indirir."""
    mid = model_id.strip().lower()
    entry = LOCAL_MODEL_CATALOG.get(mid)
    if not entry:
        raise ValueError(f"Bilinmeyen yerel model: {model_id}")

    dest_dir = target_dir or default_model_install_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    files: list[tuple[str, str, bool]] = entry["files"]
    label = str(entry["label"])

    def notify(pct: int, detail: str) -> None:
        if on_progress:
            on_progress(pct, detail)

    timeout = httpx.Timeout(connect=15.0, read=120.0, write=30.0, pool=15.0)
    primary_path = dest_dir / files[0][0]
    total_files = len(files)

    with httpx.Client(follow_redirects=True, timeout=timeout, headers={"User-Agent": "Zyros"}) as client:
        for idx, (fname, url, required) in enumerate(files):
            if cancel_event and cancel_event.is_set():
                raise DownloadCancelled("İndirme iptal edildi.")
            final_path = dest_dir / fname
            part_path = Path(str(final_path) + ".part")
            base_pct = int((idx / total_files) * 95) + 2
            span_pct = max(12, int(93 / total_files))
            last_pct = base_pct
            last_emit = 0.0

            def on_bytes(done: int, total: int, _fn=fname, _base=base_pct, _span=span_pct) -> None:
                nonlocal last_pct, last_emit
                now = time.monotonic()
                if total > 0:
                    pct = min(_base + _span, _base + int((done / total) * _span))
                    detail = f"{_fn} · {_fmt_size(done)} / {_fmt_size(total)}"
                else:
                    pct = min(_base + _span - 2, last_pct + 1)
                    detail = f"{_fn} · {_fmt_size(done)}"
                if pct >= last_pct + 2 or (now - last_emit) >= 0.25:
                    last_pct = pct
                    last_emit = now
                    notify(pct, detail)

            notify(base_pct, f"{fname} indiriliyor…")
            try:
                _stream_to_part(
                    client, url, part_path,
                    on_bytes=on_bytes, cancel_event=cancel_event, allow_resume=True, expect_binary=True,
                )
            except httpx.HTTPStatusError as exc:
                if not required and exc.response.status_code == 404:
                    part_path.unlink(missing_ok=True)
                    continue
                raise
            os.replace(part_path, final_path)

    notify(100, f"{label} hazır.")
    return primary_path


def download_asr_model(
    model_id: str = "whisper_small",
    target_root: Path | None = None,
    on_progress: Callable[[int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """CTranslate2 tabanlı Türkçe Whisper ASR model dosyalarını indirir."""
    aid = model_id.strip().lower()
    entry = ASR_MODEL_CATALOG.get(aid)
    if not entry:
        raise ValueError(f"Bilinmeyen Whisper modeli: {model_id}")

    model_dir = (target_root or default_asr_install_dir()) / str(entry["subdir"])
    model_dir.mkdir(parents=True, exist_ok=True)
    label = str(entry["label"])
    base_url = str(entry["base_url"]).rstrip("/")
    files: list[tuple[str, bool]] = entry["files"]

    def notify(pct: int, detail: str) -> None:
        if on_progress:
            on_progress(pct, detail)

    timeout = httpx.Timeout(connect=15.0, read=120.0, write=30.0, pool=15.0)
    with httpx.Client(follow_redirects=True, timeout=timeout, headers={"User-Agent": "Zyros"}) as client:
        for idx, (fname, required) in enumerate(files):
            if cancel_event and cancel_event.is_set():
                raise DownloadCancelled("İndirme iptal edildi.")
            final_path = model_dir / fname
            part_path = Path(str(final_path) + ".part")
            is_json = fname.lower().endswith(".json")
            is_bin = fname == "model.bin"
            last_pct = 10
            last_emit = 0.0

            def on_bytes(done: int, total: int, _fn=fname, _bin=is_bin) -> None:
                nonlocal last_pct, last_emit
                if not _bin:
                    return
                now = time.monotonic()
                if total > 0:
                    pct = min(98, max(12, 12 + int((done / total) * 86)))
                    detail = f"{label} · {_fmt_size(done)} / {_fmt_size(total)}"
                else:
                    pct = min(95, last_pct + 1)
                    detail = f"{label} · {_fmt_size(done)}"
                if pct >= last_pct + 2 or (now - last_emit) >= 0.2:
                    last_pct = pct
                    last_emit = now
                    notify(pct, detail)

            if not is_bin:
                notify(min(10, 2 + idx * 2), f"{fname} indiriliyor…")
            else:
                notify(12, f"{label} ses modeli indiriliyor…")

            try:
                _stream_to_part(
                    client, f"{base_url}/{fname}", part_path,
                    on_bytes=on_bytes, cancel_event=cancel_event,
                    allow_resume=is_bin, expect_binary=is_bin,
                )
            except httpx.HTTPStatusError as exc:
                if not required and exc.response.status_code == 404:
                    part_path.unlink(missing_ok=True)
                    continue
                raise

            if is_json:
                try:
                    parsed = json.loads(part_path.read_text(encoding="utf-8"))
                except Exception as exc:
                    part_path.unlink(missing_ok=True)
                    raise ValueError(f"{fname} geçerli JSON değil.") from exc
                if not isinstance(parsed, dict):
                    part_path.unlink(missing_ok=True)
                    raise ValueError(f"{fname} geçerli JSON nesnesi değil.")

            os.replace(part_path, final_path)

    if not (model_dir / "model.bin").is_file():
        raise RuntimeError(f"{label} model.bin dosyası oluşturulamadı.")
    notify(100, f"{label} hazır.")
    return model_dir

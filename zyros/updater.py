"""GitHub Releases üzerinden otomatik güncelleme denetimi, SHA-256 doğrulama ve kurulum."""
from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
from typing import Any, Callable

import httpx

from zyros import downloads
from zyros.config import IS_FROZEN, ROOT, settings
from zyros.version import RELEASES_API, __version__

log = logging.getLogger(__name__)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0)
NEW_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


def parse_version(tag: str) -> tuple[int, ...]:
    """'v1.2.3' veya '1.2.3-beta' dizgesini karşılaştırılabilir sayı demetine çevirir."""
    clean = str(tag or "").strip().lstrip("vV")
    nums = [int(m) for m in re.findall(r"\d+", clean.split("-", 1)[0])]
    return tuple(nums) if nums else (0,)


def is_newer(remote: str, current: str = __version__) -> bool:
    r = parse_version(remote)
    c = parse_version(current)
    width = max(len(r), len(c))
    r_pad = r + (0,) * (width - len(r))
    c_pad = c + (0,) * (width - len(c))
    return r_pad > c_pad


def select_release_asset(
    assets: list[dict[str, Any]],
    prefer_installer: bool = True,
) -> dict[str, Any] | None:
    """Sürüm varlıkları arasından Windows kurulum (.exe) veya taşınabilir (.zip) paketini seçer."""
    valid = [a for a in assets if isinstance(a, dict) and a.get("name") and a.get("browser_download_url")]
    installer = next(
        (a for a in valid if re.match(r"^ZyrosSetup-.*\.exe$", str(a["name"]), re.I)),
        None,
    )
    portable = next(
        (a for a in valid if re.match(r"^Zyros-.*-win-x64\.zip$", str(a["name"]), re.I)),
        None,
    )
    if prefer_installer:
        return installer or portable
    return portable or installer


def find_sha256_asset(assets: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next(
        (a for a in assets if str(a.get("name") or "").lower() == "sha256sums.txt" and a.get("browser_download_url")),
        None,
    )


def check_for_update(
    current_version: str = __version__,
    api_url: str = RELEASES_API,
) -> dict[str, Any]:
    """GitHub Releases API üzerinden daha yeni bir sürüm olup olmadığını denetler."""
    try:
        resp = httpx.get(
            api_url,
            follow_redirects=True,
            timeout=10.0,
            headers={"User-Agent": f"Zyros/{current_version}", "Accept": "application/vnd.github+json"},
        )
        if resp.status_code == 404:
            return {"available": False, "current": current_version, "latest": current_version, "message": "Henüz yayınlanmış sürüm yok."}
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        log.debug("Güncelleme denetimi başarısız: %s", exc)
        return {"available": False, "current": current_version, "latest": current_version, "error": str(exc)}

    tag = str(data.get("tag_name") or "").strip()
    latest = tag.lstrip("vV") or current_version
    if not tag or not is_newer(tag, current_version):
        return {
            "available": False,
            "current": current_version,
            "latest": latest,
            "html_url": str(data.get("html_url") or ""),
            "message": f"Zyros güncel (v{current_version}).",
        }

    assets = data.get("assets") or []
    prefer_installer = not (IS_FROZEN and (ROOT / ".portable").exists())
    asset = select_release_asset(assets, prefer_installer=prefer_installer)
    if asset is None:
        return {
            "available": False,
            "current": current_version,
            "latest": latest,
            "html_url": str(data.get("html_url") or ""),
            "message": f"Yeni sürüm bulundu (v{latest}) ancak Windows paketi henüz eklenmemiş.",
        }

    sha_asset = find_sha256_asset(assets)
    return {
        "available": True,
        "current": current_version,
        "latest": latest,
        "tag": tag,
        "notes": str(data.get("body") or "").strip()[:1200],
        "asset_name": str(asset["name"]),
        "download_url": str(asset["browser_download_url"]),
        "size_bytes": int(asset.get("size") or 0),
        "sha256_url": str(sha_asset["browser_download_url"]) if sha_asset else "",
        "html_url": str(data.get("html_url") or ""),
    }


def verify_sha256(file_path: Path, expected_hex: str) -> bool:
    """Dosyanın SHA-256 özetini akış halinde hesaplayıp beklenen değerle karşılaştırır."""
    h = hashlib.sha256()
    with file_path.open("rb") as fh:
        while True:
            buf = fh.read(262_144)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest().lower() == expected_hex.strip().lower()


def _parse_sha256_for_asset(sums_text: str, asset_name: str) -> str | None:
    target = asset_name.strip().lower()
    for line in sums_text.splitlines():
        m = re.match(r"^\s*([a-fA-F0-9]{64})\s+\*?(.+?)\s*$", line)
        if not m:
            continue
        digest, fname = m.group(1), Path(m.group(2).strip()).name.lower()
        if fname == target:
            return digest.lower()
    return None


def download_update(
    update_info: dict[str, Any],
    dest_dir: Path | None = None,
    on_progress: Callable[[int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Güncelleme paketini indirir ve varsa SHA256SUMS.txt ile doğrular."""
    url = str(update_info.get("download_url") or "").strip()
    name = Path(str(update_info.get("asset_name") or "ZyrosUpdate.exe")).name
    if not url:
        raise ValueError("Güncelleme indirme bağlantısı eksik.")

    target_dir = dest_dir or (settings.data_dir / "updates")
    target_dir.mkdir(parents=True, exist_ok=True)
    final_path = target_dir / name
    part_path = Path(str(final_path) + ".part")

    def notify(pct: int, msg: str) -> None:
        if on_progress:
            on_progress(pct, msg)

    notify(3, f"{name} indiriliyor…")
    timeout = httpx.Timeout(connect=15.0, read=120.0, write=30.0, pool=15.0)
    with httpx.Client(follow_redirects=True, timeout=timeout, headers={"User-Agent": f"Zyros/{__version__}"}) as client:
        def on_bytes(done: int, total: int) -> None:
            pct = min(92, max(5, 5 + int((done / total) * 87))) if total > 0 else 45
            notify(pct, f"{name} ({downloads._fmt_size(done)}" + (f" / {downloads._fmt_size(total)})" if total > 0 else ")"))

        downloads._stream_to_part(
            client, url, part_path,
            on_bytes=on_bytes, cancel_event=cancel_event, allow_resume=True, expect_binary=True,
        )

        sha_url = str(update_info.get("sha256_url") or "").strip()
        if sha_url:
            notify(95, "SHA-256 doğrulaması yapılıyor…")
            sha_resp = client.get(sha_url)
            sha_resp.raise_for_status()
            expected = _parse_sha256_for_asset(sha_resp.text, name)
            if expected and not verify_sha256(part_path, expected):
                part_path.unlink(missing_ok=True)
                raise ValueError(f"{name} SHA-256 doğrulamasından geçemedi.")

    os.replace(part_path, final_path)
    notify(100, f"{name} indirildi.")
    return final_path


def launch_update_installer(downloaded_path: Path, current_pid: int | None = None) -> str:
    """İndirilen kurulum (.exe) veya taşınabilir arşivi (.zip) uygular."""
    pid = current_pid or os.getpid()
    suffix = downloaded_path.suffix.lower()
    if suffix == ".exe":
        subprocess.Popen(
            [str(downloaded_path), "/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW | DETACHED | NEW_GROUP,
        )
        return "Güncelleme yükleyicisi başlatıldı; Zyros yeniden başlatılacak."

    if suffix == ".zip":
        staging = settings.data_dir / "updates" / "staging"
        if staging.exists():
            import shutil
            shutil.rmtree(staging, ignore_errors=True)
        downloads._safe_extract_zip(downloaded_path, staging)
        exe_in_staging = staging / "Zyros.exe"
        if not exe_in_staging.is_file():
            found = next(staging.rglob("Zyros.exe"), None)
            if found is not None:
                staging = found.parent
                exe_in_staging = found
        if not IS_FROZEN:
            return f"Güncelleme arşivi açıldı: {staging}"
        if not exe_in_staging.is_file():
            raise RuntimeError("Güncelleme arşivinde Zyros.exe bulunamadı.")

        cmd_path = Path(tempfile.gettempdir()) / "zyros-apply-update.cmd"
        src_q = str(staging)
        dst_q = str(ROOT)
        exe_q = str(ROOT / "Zyros.exe")
        script = (
            "@echo off\r\n"
            "setlocal\r\n"
            f":waitloop\r\n"
            f"tasklist /FI \"PID eq {pid}\" 2>NUL | find /I \"{pid}\" >NUL\r\n"
            "if not errorlevel 1 (\r\n"
            "  timeout /t 1 /nobreak >NUL\r\n"
            "  goto waitloop\r\n"
            ")\r\n"
            f"robocopy \"{src_q}\" \"{dst_q}\" /E /XD data skills /R:4 /W:1 >NUL\r\n"
            f"start \"\" \"{exe_q}\"\r\n"
            f"rmdir /s /q \"{src_q}\" >NUL 2>&1\r\n"
            "del \"%~f0\" >NUL 2>&1\r\n"
        )
        cmd_path.write_text(script, encoding="utf-8")
        subprocess.Popen(
            ["cmd", "/c", str(cmd_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW | DETACHED | NEW_GROUP,
        )
        return "Güncelleme uygulanıyor; Zyros yeniden başlatılacak."

    raise ValueError(f"Desteklenmeyen güncelleme dosyası: {downloaded_path.name}")

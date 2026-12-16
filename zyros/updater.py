"""GitHub Releases üzerinden otomatik güncelleme denetimi, SHA-256 doğrulama ve kurulum."""
from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import threading
from typing import Any, Callable, Iterator
import zipfile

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
    if asset is None or (not prefer_installer and str(asset["name"]).lower().endswith(".exe")):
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


def _sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as fh:
        while buf := fh.read(262_144):
            h.update(buf)
    return h.hexdigest()


def verify_sha256(file_path: Path, expected_hex: str) -> bool:
    """Dosyanın SHA-256 özetini akış halinde hesaplayıp beklenen değerle karşılaştırır."""
    return _sha256(file_path) == expected_hex.strip().lower()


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
    """Güncelleme paketini indirir. Dağıtılan uygulamada SHA-256 zorunludur."""
    url = str(update_info.get("download_url") or "").strip()
    name = str(update_info.get("asset_name") or "ZyrosUpdate.exe")
    sha_url = str(update_info.get("sha256_url") or "").strip()
    if not re.fullmatch(r"Zyros[\w.+-]*\.(?:exe|zip)", name, re.I):
        raise ValueError("Güvensiz güncelleme dosyası adı.")
    if not url:
        raise ValueError("Güncelleme indirme bağlantısı eksik.")
    if IS_FROZEN and not sha_url:
        raise ValueError("Güncelleme için SHA256SUMS.txt gerekli.")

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

        if sha_url:
            notify(95, "SHA-256 doğrulaması yapılıyor…")
            sha_resp = client.get(sha_url)
            sha_resp.raise_for_status()
            expected = _parse_sha256_for_asset(sha_resp.text, name)
            if not expected or not verify_sha256(part_path, expected):
                part_path.unlink(missing_ok=True)
                raise ValueError(f"{name} SHA-256 doğrulamasından geçemedi.")

    os.replace(part_path, final_path)
    notify(100, f"{name} indirildi.")
    return final_path


# Yedek uygulama dizinindedir. Aynı kullanıcıya ait iki kurulum birbirinin
# yedeğini göremez. Dosya adı dışında bir konum veya çalıştırma komutu okunmaz.
_BACKUP_NAME = re.compile(r"\.zyros-rollback-(\d+(?:\.\d+){1,3}(?:-[\w.-]+)?)-([0-9a-f]{64})\.zip")


def _check_local(path: Path) -> None:
    attrs = path.lstat()
    if stat.S_ISLNK(attrs.st_mode) or getattr(attrs, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"Güncelleme yolunda bağlantı kullanılamaz: {path.name}")


def _payload_files(root: Path) -> Iterator[Path]:
    exe, internal = root / "Zyros.exe", root / "_internal"
    if not exe.is_file() or not internal.is_dir():
        raise ValueError("Zyros.exe veya _internal klasörü eksik.")
    _check_local(exe)
    _check_local(internal)
    if not exe.stat().st_size or not any(internal.iterdir()):
        raise ValueError("Zyros.exe veya _internal klasörü boş.")
    yield exe

    def visit(folder: Path) -> Iterator[Path]:
        for entry in folder.iterdir():
            _check_local(entry)
            if entry.is_dir():
                yield from visit(entry)
            elif entry.is_file():
                yield entry
            else:
                raise ValueError(f"Geçersiz uygulama dosyası: {entry.name}")

    yield from visit(internal)


def _backup_current(work: Path) -> None:
    """Yalnızca PyInstaller dosyalarını yedekle, ZIP tamamlanmadan yayımlama."""
    temp = work / "snapshot.zip"
    with zipfile.ZipFile(temp, "x", strict_timestamps=False) as archive:
        for path in _payload_files(ROOT):
            archive.write(path, path.relative_to(ROOT))
    with zipfile.ZipFile(temp) as archive:
        if archive.testzip() is not None:
            raise ValueError("Geri alma yedeği doğrulanamadı.")
    target = ROOT / f".zyros-rollback-{__version__}-{_sha256(temp)}.zip"
    os.replace(temp, target)


def _previous_backup() -> tuple[Path, str, str]:
    if not IS_FROZEN:
        raise RuntimeError("Geri alma yalnızca paketlenmiş Zyros sürümlerinde kullanılabilir.")
    for path in sorted(ROOT.glob(".zyros-rollback-*.zip"), key=lambda p: p.lstat().st_mtime_ns, reverse=True):
        match = _BACKUP_NAME.fullmatch(path.name)
        if match and is_newer(__version__, match[1]) and path.is_file():
            _check_local(path)
            return path, match[1], match[2]
    raise RuntimeError("Geri alınabilecek önceki bir sürüm yok.")


def rollback_info() -> dict[str, Any]:
    """Arayüz için hızlı durum sorgusu. Geri alırken paketin tamamı doğrulanır."""
    try:
        path, version, _ = _previous_backup()
        if not zipfile.is_zipfile(path):
            raise ValueError("Geri alma yedeği bozuk.")
    except (OSError, ValueError, RuntimeError) as exc:
        return {"available": False, "version": "", "message": str(exc)}
    return {"available": True, "version": version, "message": f"Zyros v{version} sürümüne geri dönülebilir."}


# Komut sabittir. Boşluk, tırnak, % ve & içeren yollar komut olarak yorumlanmaz.
# Aynı diskte iki bileşeni değiştir. İkinci adımda hata olursa eskisini geri koy.
_APPLY = r"""
$ErrorActionPreference = 'Stop'
$root = $env:ZYROS_UPDATE_ROOT
$work = [IO.Path]::GetFullPath($env:ZYROS_UPDATE_WORK)
if ([IO.Path]::GetDirectoryName($work) -ne $root -or
    [IO.Path]::GetFileName($work) -notmatch '^\.zyros-stage-[a-z0-9_]+$' -or
    ([IO.File]::GetAttributes($work) -band [IO.FileAttributes]::ReparsePoint)) { exit 1 }
$exe = [IO.Path]::Combine($root, 'Zyros.exe')
$live = [IO.Path]::Combine($root, '_internal')
$saved = [IO.Path]::Combine($work, 'saved')
$savedExe = [IO.Path]::Combine($work, 'saved.exe')
function Confirm-ZyrosVersion {
    $start = [Diagnostics.ProcessStartInfo]::new($exe, '--version')
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true
    $probe = [Diagnostics.Process]::Start($start)
    try {
        $output = $probe.StandardOutput.ReadToEndAsync()
        if (!$probe.WaitForExit(30000)) {
            $probe.Kill()
            $probe.WaitForExit()
            throw 'Version check timed out'
        }
        if ($probe.ExitCode -ne 0 -or !$output.Wait(2000) -or
            $output.Result.Trim() -cne "Zyros $env:ZYROS_UPDATE_VERSION") {
            throw 'Unexpected Zyros version'
        }
    } finally { $probe.Dispose() }
}
$parent = Get-Process -Id ([int]$env:ZYROS_UPDATE_PID) -ErrorAction SilentlyContinue
if ($parent -and !$parent.WaitForExit(120000)) { exit 1 }
$env:ZYROS_UPDATE_RESULT = 'failed'
try {
    if ($env:ZYROS_UPDATE_SETUP) {
        $stream = [IO.File]::OpenRead($env:ZYROS_UPDATE_SETUP)
        try {
            $sha = [Security.Cryptography.SHA256]::Create()
            try { $hash = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '') }
            finally { $sha.Dispose() }
        } finally { $stream.Dispose() }
        if ($hash -ne $env:ZYROS_UPDATE_HASH) { throw 'Setup SHA-256' }
    }
    [IO.Directory]::Move($live, $saved)
    try {
        [IO.File]::Move($exe, $savedExe)
        try {
            if ($env:ZYROS_UPDATE_SETUP) {
                $argsText = '/SILENT /NORESTART /DIR="{0}"' -f $root
                $installer = [Diagnostics.Process]::Start($env:ZYROS_UPDATE_SETUP, $argsText)
                $installer.WaitForExit()
                if ($installer.ExitCode -ne 0) { throw "Setup: $($installer.ExitCode)" }
            } else {
                [IO.Directory]::Move([IO.Path]::Combine($work, 'app', '_internal'), $live)
                [IO.File]::Move([IO.Path]::Combine($work, 'app', 'Zyros.exe'), $exe)
            }
            Confirm-ZyrosVersion
        } catch {
            if ([IO.File]::Exists($exe)) { [IO.File]::Move($exe, [IO.Path]::Combine($work, 'failed.exe')) }
            [IO.File]::Move($savedExe, $exe)
            throw
        }
    } catch {
        if ([IO.Directory]::Exists($live)) { [IO.Directory]::Move($live, [IO.Path]::Combine($work, 'failed')) }
        [IO.Directory]::Move($saved, $live)
        throw
    }
    $env:ZYROS_UPDATE_RESULT = 'verified'
    if ($env:ZYROS_UPDATE_OLD) { [IO.File]::Delete($env:ZYROS_UPDATE_OLD) }
    [IO.Directory]::Delete($work, $true)
} catch {
    [IO.File]::WriteAllText([IO.Path]::Combine($work, 'error.txt'), $_.ToString())
} finally {
    if ($env:ZYROS_UPDATE_RESULT -eq 'verified' -or
        (![IO.File]::Exists($savedExe) -and ![IO.Directory]::Exists($saved))) {
        [Diagnostics.Process]::Start($exe)
    }
}
"""


def _schedule_update(package: Path, pid: int, *, rollback: bool = False) -> None:
    if not package.is_file() or not package.stat().st_size:
        raise ValueError("Güncelleme paketi yok veya boş.")
    setup = package.suffix.lower() == ".exe"
    if rollback:
        match = _BACKUP_NAME.fullmatch(package.name)
    else:
        pattern = r"ZyrosSetup-(\d+\.\d+\.\d+)\.exe" if setup else r"Zyros-(\d+\.\d+\.\d+)-win-x64\.zip"
        match = re.fullmatch(pattern, package.name, re.I)
    if not match:
        raise ValueError("Geçersiz güncelleme paketi adı veya sürümü.")
    version = match[1]
    _check_local(package)
    if any(d.resolve().is_relative_to(ROOT / "_internal") for d in (settings.data_dir, settings.skills_dir)):
        raise RuntimeError("Kullanıcı verileri _internal içindeyken güncelleme yapılamaz.")
    work = Path(tempfile.mkdtemp(prefix=".zyros-stage-", dir=ROOT))
    try:
        if setup:
            setup_hash = _sha256(package)
        else:
            downloads._safe_extract_zip(package, work / "app")
            list(_payload_files(work / "app"))
        old = ""
        if rollback:
            list(_payload_files(ROOT))
            # Yalnızca başarılı geri yüklemeden sonra tüketilen yedeği sil.
            old = str(package)
        else:
            try:
                previous, _, digest = _previous_backup()
                if verify_sha256(previous, digest):
                    old = str(previous)
            except RuntimeError:
                pass
            _backup_current(work)
        env = dict(
            os.environ, ZYROS_UPDATE_ROOT=str(ROOT), ZYROS_UPDATE_WORK=str(work),
            ZYROS_UPDATE_PID=str(int(pid)), ZYROS_UPDATE_OLD=old,
            ZYROS_UPDATE_VERSION=version,
            ZYROS_UPDATE_SETUP=str(package.resolve(strict=True)) if setup else "",
            ZYROS_UPDATE_HASH=setup_hash if setup else "",
            PYINSTALLER_RESET_ENVIRONMENT="1",
        )
        ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        subprocess.Popen(
            [str(ps), "-NoProfile", "-NonInteractive", "-Command", _APPLY],
            env=env, cwd=ROOT,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW | NEW_GROUP,
        )
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise


def rollback_update() -> str:
    """Başarılı dönüşte çağıran uygulamayı kapatır. Yardımcı işlem geri yükler."""
    archive, version, digest = _previous_backup()
    if not verify_sha256(archive, digest):
        raise ValueError("Geri alma yedeği SHA-256 doğrulamasından geçemedi.")
    _schedule_update(archive, os.getpid(), rollback=True)
    return f"Zyros v{version} sürümüne dönülüyor. Uygulama yeniden başlatılacak."


def launch_update_installer(downloaded_path: Path, current_pid: int | None = None) -> str:
    """İndirilen kurulum (.exe) veya taşınabilir arşivi (.zip) uygular."""
    suffix = downloaded_path.suffix.lower()
    if suffix not in (".exe", ".zip"):
        raise ValueError(f"Desteklenmeyen güncelleme dosyası: {downloaded_path.name}")
    if IS_FROZEN:
        if suffix == ".exe" and (ROOT / ".portable").exists():
            raise ValueError("Taşınabilir Zyros için ZIP güncellemesi gerekli.")
        _schedule_update(downloaded_path, current_pid or os.getpid())
        return "Güncelleme uygulanıyor. Zyros yeniden başlatılacak."

    if suffix == ".exe":
        subprocess.Popen(
            [str(downloaded_path), "/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW | DETACHED | NEW_GROUP,
        )
        return "Güncelleme yükleyicisi başlatıldı. Zyros yeniden başlatılacak."

    updates = settings.data_dir / "updates"
    updates.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="staging-", dir=updates))
    downloads._safe_extract_zip(downloaded_path, staging)
    return f"Güncelleme arşivi açıldı: {staging}"

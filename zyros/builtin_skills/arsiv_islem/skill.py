"""ZIP arşivi oluşturma, listeleme ve Zip-Slip korumalı çıkartma işlemleri."""
from __future__ import annotations

import os
import zipfile
from pathlib import Path


def _resolve_path(raw: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser((raw or "").strip())))


def run(action: str, source: str, destination: str = "") -> str:
    act = (action or "").strip().lower()
    src = _resolve_path(source)
    if not src.exists():
        return f"HATA: Kaynak bulunamadı: {src}"

    if act == "list":
        if not src.is_file() or not zipfile.is_zipfile(src):
            return f"HATA: Geçerli bir ZIP arşivi değil: {src}"
        with zipfile.ZipFile(src, "r") as zf:
            infos = zf.infolist()
        if not infos:
            return f"{src.name} arşivi boş."
        lines = [f"{src.name} içeriği ({len(infos)} öğe):"]
        for info in infos[:40]:
            kb = max(1, info.file_size // 1024) if not info.is_dir() else 0
            tag = " [klasör]" if info.is_dir() else f" ({kb} KB)"
            lines.append(f"- {info.filename}{tag}")
        if len(infos) > 40:
            lines.append(f"... ve {len(infos) - 40} öğe daha")
        return "\n".join(lines)

    if act == "zip":
        dest = _resolve_path(destination) if destination and destination.strip() else src.with_suffix(".zip")
        if dest.is_dir():
            dest = dest / f"{src.name}.zip"
        dest.parent.mkdir(parents=True, exist_ok=True)
        count = 0
        with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            if src.is_file():
                zf.write(src, arcname=src.name)
                count = 1
            else:
                for root, _, files in os.walk(src):
                    root_p = Path(root)
                    for fname in files:
                        fpath = root_p / fname
                        if fpath.resolve() == dest.resolve():
                            continue
                        zf.write(fpath, arcname=str(fpath.relative_to(src.parent)))
                        count += 1
        kb = max(1, dest.stat().st_size // 1024)
        return f"ZIP oluşturuldu: {dest} ({count} dosya, {kb} KB)"

    if act == "unzip":
        if not src.is_file() or not zipfile.is_zipfile(src):
            return f"HATA: Geçerli bir ZIP arşivi değil: {src}"
        dest = _resolve_path(destination) if destination and destination.strip() else src.with_suffix("")
        dest.mkdir(parents=True, exist_ok=True)
        dest_resolved = dest.resolve()
        extracted = 0
        with zipfile.ZipFile(src, "r") as zf:
            members = zf.infolist()
            for info in members:
                target = (dest_resolved / info.filename).resolve()
                if target != dest_resolved and not target.is_relative_to(dest_resolved):
                    return f"HATA: Güvensiz arşiv yolu engellendi (Zip-Slip): {info.filename}"
            for info in members:
                target = (dest_resolved / info.filename).resolve()
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as in_f, target.open("wb") as out_f:
                        out_f.write(in_f.read())
                    extracted += 1
        return f"Arşiv çıkartıldı ({extracted} dosya): {dest}"

    return "HATA: Geçersiz action. Kullanılabilir değerler: zip, unzip, list."

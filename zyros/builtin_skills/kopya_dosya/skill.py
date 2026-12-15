"""Önizlemede doğrulanan kopyaları aynı disk üzerinde ayrı bir klasöre taşır."""
from collections import defaultdict
import hashlib
import os
from pathlib import Path
import re
import stat

QUARANTINE = ".zyros-kopya"


def _link(file):
    return file.is_symlink() or bool(getattr(file.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _files(root):
    def fail(exc):
        raise exc

    for current, dirs, files in os.walk(root, onerror=fail):
        parent = Path(current)
        dirs[:] = [d for d in sorted(dirs) if d.casefold() not in {QUARANTINE, ".git"} and not _link(parent / d)]
        for name in sorted(files):
            p = parent / name
            if not _link(p) and p.is_file() and p.stat().st_nlink == 1:
                yield p


def _hash(p):
    digest = hashlib.sha256()
    with p.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _plan(root):
    groups = defaultdict(list)
    for i, path in enumerate(_files(root)):
        if i >= 50000:
            raise ValueError("50.000 dosya sınırı aşıldı. Daha küçük klasör seçin.")
        if size := path.stat().st_size:
            groups[size].append(path)
    moves = []
    digest = hashlib.sha256(str(root).encode())
    for size, paths in sorted(groups.items(), reverse=True):
        if len(paths) < 2:
            continue
        keep = {}
        for file in paths:
            key = _hash(file)
            if key in keep:
                moves.append((keep[key], file, key))
                digest.update(f"{keep[key]}\0{file}\0{key}".encode())
                if len(moves) >= 15:
                    return moves, digest.hexdigest()[:16]
            else:
                keep[key] = file
    return moves, digest.hexdigest()[:16]


def _move(source, target, base):
    if target.exists() or target.is_symlink() or _link(source) or not source.resolve().is_relative_to(base):
        raise ValueError(f"Çakışma veya bağlantı ({target}).")
    parent = target.parent
    while parent != base:
        if parent.exists() and _link(parent):
            raise ValueError(f"Bağlantılı hedef klasör ({parent}).")
        parent = parent.parent
    target.parent.mkdir(parents=True, exist_ok=True)
    source.rename(target)


def run(action: str = "", path: str = "", token: str = "") -> str:
    try:
        root = Path(path).expanduser().resolve()
        if not path.strip() or not root.is_dir() or root == root.parent or QUARANTINE in root.parts:
            return "HATA: Taranacak alt klasörü seçin."
        store = root / QUARANTINE
        if store.exists() and _link(store):
            return "HATA: Ayırma klasörü bağlantı olamaz."
        if action == "restore":
            if not re.fullmatch("[a-f0-9]{16}", token):
                return "HATA: Geçerli önizleme kodu gerekli."
            batch = store / token
            if not batch.is_dir() or _link(batch):
                return "HATA: Ayrılmış kopya grubu bulunamadı."
            files = list(_files(batch))
            if any((root / f.relative_to(batch)).exists() for f in files):
                return "HATA: Bir hedef zaten var, geri yükleme başlatılmadı."
            for f in files:
                _move(f, root / f.relative_to(batch), root)
            return f"{len(files)} dosya geri yüklendi."
        if action not in ("clean", "preview"):
            return "HATA: Geçersiz işlem."
        moves, expected = _plan(root)
        if not moves:
            return "Aynı içeriğe sahip dosya bulunamadı."
        if action == "preview":
            rows = [f"Kalır • {a.relative_to(root)} | Ayrılır • {b.relative_to(root)}" for a, b, _ in moves]
            return f"Önizleme • en çok 15 kopya • token {expected}\n" + "\n".join(rows)
        if expected != token:
            return "HATA: Önce yeni bir önizleme yapın ve onaylanan kodu kullanın."
        batch = store / token
        for keep, file, key in moves:
            if _hash(keep) != key or _hash(file) != key:
                return f"HATA: Dosya değişti, işlem durduruldu. Geri yükleme kodu {token}."
            _move(file, batch / file.relative_to(root), root)
        return f"{len(moves)} kopya ayrıldı • {batch} • Geri yükleme kodu {token}."
    except (OSError, ValueError) as exc:
        return f"HATA: İşlem durdu ({exc}). Gerekirse restore kullanın."

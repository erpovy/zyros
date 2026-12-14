"""Yazılım proje analizi, TODO/FIXME tarayıcı, .env anahtar denetimi, bağımlılık özeti ve snippet kasası."""
from __future__ import annotations

from collections import Counter
import json
import os
from pathlib import Path
import re

DEFAULT_REPO = Path(__file__).resolve().parents[3]
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".pytest_cache", "target"}
EXT_LANG = {
    ".py": "Python", ".js": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript",
    ".jsx": "JavaScript", ".html": "HTML", ".css": "CSS", ".json": "JSON",
    ".md": "Markdown", ".ps1": "PowerShell", ".bat": "Batch", ".sql": "SQL",
    ".rs": "Rust", ".go": "Go", ".java": "Java", ".cpp": "C++", ".c": "C", ".cs": "C#",
}
TODO_RE = re.compile(r"\b(TODO|FIXME|BUG|HACK|XXX)\b[:\s-]*(.*)", re.I)


def _snippets_path() -> Path:
    root = Path(os.environ.get("ZYROS_DATA_DIR") or Path.home() / ".zyros")
    root.mkdir(parents=True, exist_ok=True)
    return root / "snippets.json"


def _load_snippets() -> dict[str, dict]:
    p = _snippets_path()
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_snippets(data: dict[str, dict]) -> None:
    p = _snippets_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _iter_source_files(root: Path):
    for cur, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        cp = Path(cur)
        for fname in files:
            p = cp / fname
            if p.suffix.lower() in EXT_LANG:
                yield p


def _analyze(root: Path) -> str:
    file_counts: Counter[str] = Counter()
    loc_counts: Counter[str] = Counter()
    biggest: list[tuple[int, str]] = []
    total_files = 0
    total_loc = 0
    for p in _iter_source_files(root):
        lang = EXT_LANG[p.suffix.lower()]
        try:
            lines = len(p.read_text(encoding="utf-8", errors="ignore").splitlines())
        except OSError:
            continue
        total_files += 1
        total_loc += lines
        file_counts[lang] += 1
        loc_counts[lang] += lines
        biggest.append((lines, str(p.relative_to(root))))
    if not total_files:
        return f"{root} içinde kaynak kodu bulunamadı."
    stack = [t for f, t in (("pyproject.toml", "Python"), ("requirements.txt", "Python"), ("package.json", "Node.js"), ("Cargo.toml", "Rust"), ("go.mod", "Go"), ("Dockerfile", "Docker")) if (root / f).is_file()]
    lines = [f"Proje Analizi ({root.name}): {total_files} dosya, {total_loc:,} satır kod" + (f" | Yığın: {', '.join(dict.fromkeys(stack))}" if stack else "")]
    lines.append("Diller: " + ", ".join(f"{lg} ({file_counts[lg]} dosya, {loc_counts[lg]:,} satır)" for lg, _ in loc_counts.most_common(8)))
    biggest.sort(reverse=True)
    lines.append("En büyük dosyalar: " + ", ".join(f"{rel} ({ln} satır)" for ln, rel in biggest[:5]))
    return "\n".join(lines)


def _todos(root: Path, query: str, limit: int) -> str:
    q = (query or "").strip().lower()
    hits: list[str] = []
    for p in _iter_source_files(root):
        try:
            content = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        rel = p.relative_to(root)
        for idx, line in enumerate(content.splitlines(), 1):
            m = TODO_RE.search(line)
            if m:
                tag, msg = m.group(1).upper(), m.group(2).strip()[:90]
                if q and q not in tag.lower() and q not in msg.lower() and q not in str(rel).lower():
                    continue
                hits.append(f"- {rel}:{idx} [{tag}] {msg}")
                if len(hits) >= limit:
                    return "Bulunan TODO/FIXME işaretleri:\n" + "\n".join(hits)
    return "Bulunan TODO/FIXME işaretleri:\n" + "\n".join(hits) if hits else "Kodda TODO/FIXME işareti bulunamadı."


def _env_keys(path: Path) -> set[str]:
    keys: set[str] = set()
    if not path.is_file():
        return keys
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k = s.split("=", 1)[0].strip()
        if k:
            keys.add(k)
    return keys


def _env_check(root: Path) -> str:
    env_p = root / ".env"
    ex_p = root / ".env.example"
    if not env_p.is_file() and not ex_p.is_file():
        return f"{root} içinde .env veya .env.example bulunamadı."
    k_env = _env_keys(env_p)
    k_ex = _env_keys(ex_p)
    missing = sorted(k_ex - k_env)
    extra = sorted(k_env - k_ex)
    lines = [f".env Denetimi ({root.name}): .env={len(k_env)} anahtar, .env.example={len(k_ex)} anahtar"]
    lines.append("Eksik anahtarlar (.env'de yok): " + (", ".join(missing) if missing else "yok"))
    if extra:
        lines.append("Fazla anahtarlar (.env.example'da yok): " + ", ".join(extra))
    return "\n".join(lines)


def _deps(root: Path) -> str:
    sections: list[str] = []
    req = root / "requirements.txt"
    if req.is_file():
        pkgs = [ln.strip() for ln in req.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip() and not ln.strip().startswith("#")]
        sections.append(f"requirements.txt ({len(pkgs)}): " + ", ".join(pkgs[:25]))
    pkg_json = root / "package.json"
    if pkg_json.is_file():
        try:
            pj = json.loads(pkg_json.read_text(encoding="utf-8"))
            deps = list((pj.get("dependencies") or {}).keys())
            dev_deps = list((pj.get("devDependencies") or {}).keys())
            sections.append(f"package.json: {len(deps)} bağımlılık ({', '.join(deps[:15])}), {len(dev_deps)} dev")
        except Exception:
            pass
    pyproj = root / "pyproject.toml"
    if pyproj.is_file():
        sections.append(f"pyproject.toml mevcut ({pyproj.stat().st_size} bayt)")
    return "\n".join(sections) if sections else f"{root} içinde bağımlılık dosyası bulunamadı."


def run(
    action: str = "analyze",
    path: str = "",
    name: str = "",
    code: str = "",
    language: str = "python",
    query: str = "",
    max_results: int = 30,
) -> str:
    act = (action or "analyze").strip().lower()
    lim = max(1, min(int(max_results or 30), 80))

    if act == "save_snippet":
        sname = (name or "").strip().lower()
        if not sname or not code:
            return "HATA: Snippet adı (name) ve kodu (code) boş olamaz."
        snips = _load_snippets()
        snips[sname] = {"language": (language or "text").strip(), "code": code}
        _save_snippets(snips)
        return f"Snippet '{sname}' ({snips[sname]['language']}) kaydedildi."

    if act == "get_snippet":
        sname = (name or query or "").strip().lower()
        snips = _load_snippets()
        if sname in snips:
            s = snips[sname]
            return f"[{sname} · {s.get('language', 'text')}]\n{s.get('code', '')}"
        return f"HATA: '{sname}' adlı snippet bulunamadı."

    if act == "list_snippets":
        snips = _load_snippets()
        if not snips:
            return "Kayıtlı snippet yok."
        q = (query or "").strip().lower()
        rows = [f"- {k} ({v.get('language', 'text')}, {len(str(v.get('code', '')).splitlines())} satır)" for k, v in sorted(snips.items()) if not q or q in k or q in str(v).lower()]
        return "Kayıtlı snippet'ler:\n" + "\n".join(rows) if rows else "Eşleşen snippet yok."

    if act == "delete_snippet":
        sname = (name or "").strip().lower()
        snips = _load_snippets()
        if sname not in snips:
            return f"HATA: '{sname}' adlı snippet bulunamadı."
        del snips[sname]
        _save_snippets(snips)
        return f"Snippet '{sname}' silindi."

    root = Path(os.path.expandvars(os.path.expanduser(path.strip()))) if path and path.strip() else DEFAULT_REPO
    if not root.is_dir():
        return f"HATA: Klasör bulunamadı: {root}"

    if act == "analyze":
        return _analyze(root)
    if act == "todos":
        return _todos(root, query, lim)
    if act == "env_check":
        return _env_check(root)
    if act == "deps":
        return _deps(root)
    return "HATA: Geçersiz action."

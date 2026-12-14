"""Git deposu dal, değişiklik, diff, dallar, stash, arama, katkı ve çoklu depo özeti."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DEFAULT_REPO = Path(__file__).resolve().parents[3]


def _git(repo: Path, *args: str) -> tuple[int, str]:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=15, creationflags=NO_WINDOW,
    )
    out = (proc.stdout or proc.stderr or "").strip()
    return proc.returncode, out


def _multi_status(root: Path) -> str:
    repos = [p for p in sorted(root.iterdir(), key=lambda x: x.name.lower()) if p.is_dir() and (p / ".git").exists()]
    if (root / ".git").exists() and root not in repos:
        repos.insert(0, root)
    if not repos:
        return f"{root} altında Git deposu bulunamadı."
    lines = [f"Çoklu Git Durumu ({root}, {len(repos)} depo):"]
    for rp in repos[:25]:
        rc, br = _git(rp, "branch", "--show-current")
        _, st = _git(rp, "status", "--short")
        dirty = len([ln for ln in st.splitlines() if ln.strip()])
        tag = f"{dirty} değişiklik" if dirty else "temiz"
        lines.append(f"- {rp.name}: {br if rc == 0 and br else 'detached'} ({tag})")
    return "\n".join(lines)


def run(
    path: str = "",
    open_vscode: bool = False,
    action: str = "summary",
    limit: int = 5,
    staged: bool = False,
    query: str = "",
    file: str = "",
) -> str:
    repo = Path(os.path.expandvars(os.path.expanduser(path.strip()))) if path and path.strip() else DEFAULT_REPO
    if not repo.is_dir():
        return f"HATA: Klasör bulunamadı: {repo}"

    act = (action or "summary").strip().lower()
    if act == "multi_status":
        return _multi_status(repo)

    rc, branch = _git(repo, "branch", "--show-current")
    if rc != 0:
        return f"HATA: Geçerli bir Git deposu değil ({repo}): {branch}"

    lim = max(1, min(int(limit or 5), 30))

    if act == "diff":
        args = ["diff", "--stat"]
        if staged:
            args.append("--cached")
        if file and file.strip():
            args.extend(["--", file.strip()])
        _, stat = _git(repo, *args)
        args_full = ["diff"] + (["--cached"] if staged else []) + (["--", file.strip()] if file and file.strip() else [])
        _, body = _git(repo, *args_full)
        if not stat and not body:
            return "Gösterilecek diff değişikliği yok."
        return f"Diff özeti ({repo.name}):\n{stat}\n\n{body[:3500]}"

    if act == "branches":
        _, out = _git(repo, "branch", "-a", "--format=%(refname:short) | %(committerdate:relative) | %(subject)")
        return f"Dallar ({repo.name}):\n" + "\n".join(out.splitlines()[:30]) if out else "Dal bulunamadı."

    if act == "log":
        args = ["log", f"-{lim}", "--format=%h %ad %an: %s", "--date=short"]
        if query and query.strip():
            args.extend(["--grep", query.strip(), "-i"])
        if file and file.strip():
            args.extend(["--", file.strip()])
        _, out = _git(repo, *args)
        return out or "Eşleşen commit bulunamadı."

    if act == "stash":
        _, out = _git(repo, "stash", "list")
        return f"Stash listesi:\n{out}" if out else "Kayıtlı stash yok."

    if act == "contributors":
        _, out = _git(repo, "shortlog", "-sn", "--no-merges", "HEAD")
        return f"Katkıda bulunanlar ({repo.name}):\n" + "\n".join(out.splitlines()[:20]) if out else "Katkı bilgisi yok."

    if act == "search":
        q = (query or "").strip()
        if not q:
            return "HATA: Aranacak metin (query) belirtilmelidir."
        rc_g, out = _git(repo, "grep", "-n", "-I", "-i", q)
        if rc_g != 0 or not out:
            return f"Depoda '{q}' için eşleşme bulunamadı."
        return "\n".join(out.splitlines()[:30])

    if act != "summary":
        return "HATA: Geçersiz action. Değerler: summary, diff, branches, log, stash, contributors, search, multi_status."

    _, status = _git(repo, "status", "--short")
    _, log_out = _git(repo, "log", f"-{lim}", "--oneline")
    _, stashes = _git(repo, "stash", "list")
    rc_ab, ab = _git(repo, "rev-list", "--left-right", "--count", "HEAD...@{u}")
    rc_tag, tag = _git(repo, "describe", "--tags", "--abbrev=0")

    changed = [line for line in status.splitlines() if line.strip()]
    ahead_behind = ""
    if rc_ab == 0 and len(ab.split()) == 2:
        a, b = ab.split()
        ahead_behind = f" | Uzak: ↑{a} ↓{b}"
    stash_cnt = len([ln for ln in stashes.splitlines() if ln.strip()])
    stash_part = f" | Stash: {stash_cnt}" if stash_cnt else ""
    tag_part = f" | Etiket: {tag}" if rc_tag == 0 and tag else ""

    lines = [
        f"Depo: {repo.name} | Dal: {branch or 'detached'} | Değişiklik: {len(changed)} dosya{ahead_behind}{stash_part}{tag_part}",
    ]
    if changed:
        lines.append("Değişenler:\n" + "\n".join(changed[:15]))
    if log_out:
        lines.append("Son commit'ler:\n" + log_out)

    if open_vscode:
        code_bin = shutil.which("code") or shutil.which("code.cmd")
        if code_bin:
            subprocess.Popen([code_bin, str(repo)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
            lines.append("VS Code açıldı.")
        else:
            lines.append("VS Code ('code') PATH içinde bulunamadı.")

    return "\n".join(lines)

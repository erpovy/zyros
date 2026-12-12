"""Bir Git deposunun dal, değişiklik ve son commit özetini getirir; isteğe bağlı VS Code açar."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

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


def run(path: str = "", open_vscode: bool = False) -> str:
    repo = Path(os.path.expandvars(os.path.expanduser(path.strip()))) if path and path.strip() else DEFAULT_REPO
    if not repo.is_dir():
        return f"HATA: Klasör bulunamadı: {repo}"

    rc, branch = _git(repo, "branch", "--show-current")
    if rc != 0:
        return f"HATA: Geçerli bir Git deposu değil ({repo}): {branch}"

    _, status = _git(repo, "status", "--short")
    _, log_out = _git(repo, "log", "-5", "--oneline")

    changed = [line for line in status.splitlines() if line.strip()]
    lines = [
        f"Depo: {repo.name} | Dal: {branch or 'detached'} | Değişiklik: {len(changed)} dosya",
    ]
    if changed:
        lines.append("Değişenler:\n" + "\n".join(changed[:12]))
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

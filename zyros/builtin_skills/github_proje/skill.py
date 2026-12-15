"""Git işlemleri ve mevcut uzak etiketten GitHub sürümü yayımlama."""
import os
from pathlib import Path
import re
import shutil
import subprocess


def run(action: str = "", path: str = "", message: str = "", tag: str = "") -> str:
    repo = Path(path).expanduser().resolve()
    if not path.strip() or not (repo / ".git").exists():
        return "HATA: Git deposunun kök klasörünü belirtin."
    if action == "status":
        args = ["--no-optional-locks", "-c", "core.fsmonitor=false", "status", "--short", "--branch"]
    elif action == "commit":
        if not message.strip():
            return "HATA: Commit mesajı gerekli. Yalnızca hazırlanmış değişiklikler işlenir."
        args = ["commit", "-m", message]
    elif action == "push":
        args = ["push", "origin", "HEAD"]
    elif action == "release":
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}", tag) or ".." in tag or tag.endswith("."):
            return "HATA: Uzak depodaki sürüm etiketini belirtin (ör. v1.2.0)."
        args = ["release", "create", tag, "--verify-tag", "--title", tag,
                f"--notes={message}" if message.strip() else "--generate-notes"]
    else:
        return "HATA: Geçersiz işlem."
    program = "gh" if action == "release" else "git"
    executable = shutil.which(program)
    if not executable:
        return f"HATA: {program} bulunamadı. Kurulumu ve PATH ayarını kontrol edin."
    try:
        result = subprocess.run(
            [executable, *args], cwd=repo, stdin=subprocess.DEVNULL, capture_output=True,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1", "GCM_INTERACTIVE": "never"},
            text=True, encoding="utf-8", errors="replace", timeout=90,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return "HATA: Süre aşıldı. Tekrar denemeden önce depo durumunu kontrol edin."
    except (OSError, ValueError):
        return f"HATA: {program} başlatılamadı."
    output = (result.stdout + "\n" + result.stderr).strip()
    output = re.sub(r"(https?://)[^/\s]+@", r"\1", output)[:6000]
    if result.returncode:
        return f"HATA: {program} işlemi başarısız ({result.returncode}).\n{output}"
    return output or f"{program} {action} işlemi tamamlandı."

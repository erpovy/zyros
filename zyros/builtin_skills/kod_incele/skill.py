"""Proje envanteri, statik Python incelemesi ve hata açıklamaları."""
import ast
from collections import Counter
import os
from pathlib import Path
import re
import stat

SKIP = {"node_modules", "venv", "__pycache__", "build", "dist", "vendor", "target"}
LANGUAGES = {
    ".py": "Python", ".pyw": "Python", ".js": "JavaScript", ".jsx": "JavaScript",
    ".ts": "TypeScript", ".tsx": "TypeScript", ".java": "Java", ".go": "Go", ".rs": "Rust",
    ".c": "C", ".cpp": "C++", ".cs": "C#", ".html": "HTML", ".css": "CSS", ".php": "PHP",
}
HINTS = {
    "ModuleNotFoundError": "Modül bulunamadı. Paketin seçilen sanal ortamda kurulu olduğunu kontrol edin.",
    "ImportError": "İçe aktarılan ad bulunamadı. Paket sürümünü ve döngüsel içe aktarmaları kontrol edin.",
    "NameError": "Ad tanımsız. Yazımı, kapsamı ve tanımın kullanımdan önce geldiğini kontrol edin.",
    "TypeError": "Tür veya çağrı uyumsuz. Argüman sayısını ve değerlerin türlerini kontrol edin.",
    "AttributeError": "Nesnede bu alan yok. Dönen değerin türünü ve None olasılığını kontrol edin.",
    "KeyError": "Sözlükte anahtar bulunamadı. Anahtarı doğrulayın, isteğe bağlıysa get kullanın.",
    "IndexError": "Dizi sınırı aşıldı. Erişmeden önce uzunluğu kontrol edin.",
    "ValueError": "Değer kabul edilmiyor. Giriş biçimini ve geçerli aralığı kontrol edin.",
    "ZeroDivisionError": "Bölen sıfır. Bölmeden önce sıfır durumunu ayrı ele alın.",
    "FileNotFoundError": "Dosya bulunamadı. Mutlak yolu ve çalışma klasörünü kontrol edin.",
    "PermissionError": "Erişim reddedildi. Dosya izinlerini ve kilitleyen uygulamayı kontrol edin.",
    "IndentationError": "Girintiler uyuşmuyor. Aynı blokta aynı sayıda boşluk kullanın.",
    "SyntaxError": "Sözdizimi geçersiz. Bu ve önceki satırdaki ayraçları ve tırnakları kontrol edin.",
}


def _explain(error):
    frames = re.findall(r'File "([^"]+)", line (\d+)', error)
    location = f"{Path(frames[-1][0]).name}:{frames[-1][1]} • " if frames else ""
    names = re.findall(r"\b([a-zA-Z]+Error)\b", error)
    name = names[-1] if names else "Hata"
    hint = HINTS.get(name, "İlk başarısız satıra verilen değerleri ve çağrı zincirini kontrol edin.")
    return f"{location}{name} • {hint}"


def _python(text, name):
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return [f"{name}:{exc.lineno} • {exc.msg} • {_explain(type(exc).__name__)}"]
    findings = []
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    symbols = [node.name for node in tree.body if isinstance(node, (*functions, ast.ClassDef))]
    for node in ast.walk(tree):
        if isinstance(node, functions):
            defaults = node.args.defaults + node.args.kw_defaults
            if any(isinstance(d, (ast.List, ast.Dict, ast.Set)) for d in defaults):
                findings.append(f"{name}:{node.lineno} • {node.name} değiştirilebilir varsayılan kullanıyor. "
                                "None ile başlayıp değeri işlev içinde oluşturun.")
        elif isinstance(node, ast.ExceptHandler) and node.type is None:
            findings.append(f"{name}:{node.lineno} • Çıplak except yerine beklenen hata türünü belirtin.")
        if len(findings) >= 10:
            break
    if symbols:
        findings.append(f"{name} • Tanımlar • {', '.join(symbols[:15])}")
    return findings


def _linked(path):
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _sources(root):
    if root.is_file():
        yield root
        return
    for folder, dirs, files in os.walk(root):
        parent = Path(folder)
        dirs[:] = [d for d in sorted(dirs) if not d.startswith(".") and d.lower() not in SKIP and not _linked(parent / d)]
        for name in sorted(files):
            file = parent / name
            if not name.startswith(".") and file.suffix.lower() in LANGUAGES and not _linked(file) and file.is_file():
                yield file


def run(action: str = "", path: str = "", code: str = "", error: str = "") -> str:
    if action == "explain":
        return _explain(error) if error.strip() else "HATA: Hata mesajı gerekli."
    if action != "analyze" or bool(path.strip()) == bool(code.strip()):
        return "HATA: analyze için proje yolu veya Python kodu belirtin."
    try:
        if code.strip():
            findings = _python(code, "Kod")
            return "\n".join(findings) or "Python • Sözdizimi geçerli. Belirgin uyarı yok."
        root = Path(path).expanduser()
        if not root.is_dir() and (not root.is_file() or root.suffix.lower() not in LANGUAGES):
            return "HATA: Geçerli bir proje klasörü veya kaynak dosyası seçin."
        counts, lines = Counter(), Counter()
        findings = []
        size = 0
        for i, file in enumerate(_sources(root)):
            if i >= 400 or size >= 16 * 1024**2:
                findings.insert(0, "İnceleme sınırına ulaşıldı. Daha küçük bir alt klasör seçebilirsiniz.")
                break
            name = file.name if root == file else str(file.relative_to(root))
            if file.stat().st_size > 1024**2:
                findings.append(f"{name} • 1 MiB sınırını aştığı için atlandı.")
                continue
            data = file.read_bytes()
            size += len(data)
            language = LANGUAGES[file.suffix.lower()]
            counts[language] += 1
            lines[language] += len(data.splitlines())
            if language == "Python":
                findings.extend(_python(data, name))
        summary = [f"{key} • {n} dosya, {lines[key]} satır" for key, n in counts.most_common()]
        return "\n".join(summary + findings[:60]) or "Desteklenen kaynak dosyası bulunamadı."
    except (OSError, ValueError, RecursionError) as exc:
        return f"HATA: Kod incelenemedi ({type(exc).__name__})."

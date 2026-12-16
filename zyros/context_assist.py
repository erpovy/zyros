"""İsteğe bağlı, yerel ekran yardımı. Ekran izinleri sadece bu oturum içindir."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from zyros import ocr, vision
from zyros.tools.registry import Registry, Tool, schema
from zyros.voice import dialogue
from zyros.voice.wake import normalize

Box = tuple[int, int, int, int]  # sol, üst, genişlik, yükseklik (sanal masaüstü)
_APPS = {
    "chrome": ("Google Chrome", "browser"), "msedge": ("Microsoft Edge", "browser"),
    "firefox": ("Firefox", "browser"), "brave": ("Brave", "browser"),
    "opera": ("Opera", "browser"), "code": ("VS Code", "code"),
    "cursor": ("Cursor", "code"), "explorer": ("Dosya Gezgini", "files"),
    "winword": ("Word", "word"), "excel": ("Excel", "excel"),
    "powerpnt": ("PowerPoint", "slides"), "notepad": ("Not Defteri", "notepad"),
    "spotify": ("Spotify", "spotify"), "discord": ("Discord", "discord"),
}
_COMMANDS = {
    "browser": {"yeni sekme aç": "ctrl+t", "adres çubuğuna git": "ctrl+l",
                "sayfada ara": "ctrl+f", "sonraki sekme": "ctrl+tab"},
    "code": {"komut paletini aç": "ctrl+shift+p", "dosyaya git": "ctrl+p",
             "projede ara": "ctrl+shift+f", "sorunları göster": "ctrl+shift+m"},
    "files": {"üst klasöre git": "alt+up", "klasörde ara": "ctrl+f", "adres çubuğuna git": "alt+d"},
    "word": {"belgede ara": "ctrl+f", "yazım denetimini başlat": "f7"},
    "excel": {"hücreye git": "ctrl+g", "sonraki sayfa": "ctrl+pagedown", "tabloda ara": "ctrl+f"},
    "slides": {"sunuyu başlat": "f5", "bu slayttan başlat": "shift+f5"},
    "notepad": {"metinde ara": "ctrl+f", "satıra git": "ctrl+g"},
    "spotify": {"arama alanına git": "ctrl+l", "sonraki parça": "ctrl+right"},
    "discord": {"kanala git": "ctrl+k", "kanalda ara": "ctrl+f"},
}
_DISABLED = "Ekran yardımı kapalı. Bu oturumda kullanmak için panelden izin verin."


@dataclass(frozen=True)
class Window:
    hwnd: int
    process: str
    box: Box
    focused: bool = True

    @property
    def label(self):
        return _APPS.get(self.process, (self.process, ""))[0]

    @property
    def commands(self):
        return _COMMANDS.get(_APPS.get(self.process, ("", ""))[1], {})


def _window() -> Window:
    import psutil
    import pygetwindow
    vision.ensure_dpi_aware()
    win = pygetwindow.getActiveWindow()
    user32 = vision._user32()
    own = win and vision._pid_of(user32, win._hWnd) == os.getpid()
    if own:
        win = vision.target_window()
    if not win or win.isMinimized or not win.visible:
        raise ValueError("Önce incelemek istediğiniz pencereyi öne getirin.")
    box = vision.clamp_box((win.left, win.top, win.width, win.height), vision._virtual_bounds())
    if box is None:
        raise ValueError("Pencere ekran sınırları dışında.")
    pid = vision._pid_of(user32, win._hWnd)
    process = Path(psutil.Process(pid).name()).stem.lower()[:60]
    return Window(win._hWnd, process, box, not own)


# Yalnızca sayısal koordinatlar ve işlem tipi aktarılır. Kabuk komutuna
# hedef metin, pencere başlığı veya OCR sonucu eklenmez. Tk gerektirmez.
_OVERLAY = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
Add-Type -ReferencedAssemblies System.Windows.Forms,System.Drawing -TypeDefinition @'
using System;
using System.Drawing;
using System.Windows.Forms;
using System.Runtime.InteropServices;
public class ZyrosFrame : Form {
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    public bool Pick;
    protected override bool ShowWithoutActivation { get { return !Pick; } }
    protected override CreateParams CreateParams {
        get {
            var p = base.CreateParams;
            if (!Pick) p.ExStyle |= 0x08080020; // NOACTIVATE | LAYERED | TRANSPARENT
            return p;
        }
    }
}
'@
[void][ZyrosFrame]::SetProcessDPIAware()
$b = [int[]]($env:ZYROS_FRAME.Split(','))
$f = [ZyrosFrame]::new()
$f.Pick = $b[4] -eq 1
$f.ShowInTaskbar = $false
$f.FormBorderStyle = 'None'
$f.StartPosition = 'Manual'
$f.TopMost = $true
$f.Bounds = [Drawing.Rectangle]::new($b[0],$b[1],$b[2],$b[3])
$timer = [Windows.Forms.Timer]::new()
$timer.Add_Tick({ $f.Close() })
if ($f.Pick) {
    $timer.Interval = 40000
    $f.Cursor = [Windows.Forms.Cursors]::Cross
    $f.BackColor = 'Black'
    $f.Opacity = 0.32
    $f.Add_KeyDown({ if ($_.KeyCode -eq 'Escape') { $f.Close() } })
    $f.Add_MouseDown({ $script:start = $_.Location })
    $f.Add_MouseMove({
        if ($null -ne $script:start) {
            $a = $script:start
            $p = $_.Location
            $script:rect = [Drawing.Rectangle]::new([Math]::Min($a.X,$p.X),[Math]::Min($a.Y,$p.Y),
                [Math]::Abs($a.X-$p.X),[Math]::Abs($a.Y-$p.Y))
            $f.Invalidate()
        }
    })
    $f.Add_Paint({ if ($null -ne $script:rect) { $_.Graphics.FillRectangle([Drawing.Brushes]::Cyan,$script:rect) } })
    $f.Add_MouseUp({ $f.Tag = $script:rect; $f.Close() })
} else {
    $timer.Interval = 2800
    $f.BackColor = 'Turquoise'
    $f.Opacity = 0.96
    $shape = [Drawing.Region]::new($f.ClientRectangle)
    $shape.Exclude([Drawing.Rectangle]::new(4,4,($b[2]-8),($b[3]-8)))
    $f.Region = $shape
}
$timer.Start()
[Windows.Forms.Application]::Run($f)
if ($null -ne $f.Tag) {
    $r = $f.Tag
    Write-Output ((($b[0]+$r.X),($b[1]+$r.Y),$r.Width,$r.Height) -join ',')
}
$timer.Dispose()
$f.Dispose()
"""


def _overlay(box: Box, select: bool) -> Box | None:
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-STA", "-NonInteractive", "-Command", _OVERLAY],
        env={**os.environ, "ZYROS_FRAME": ",".join(map(str, (*box, int(select))))},
        capture_output=True, text=True, timeout=48 if select else 12,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True,
    )
    result = proc.stdout.strip()
    if not select or not result:
        return None
    left, top, w, h = map(int, result.split(","))
    return vision.clamp_box((left, top, w, h), box)


def _capture(box: Box):
    from PIL import ImageGrab
    # Hiçbir koşulda tüm ekrana geri düşme.
    vision.hide_own_windows()
    x, y, w, h = box
    return ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True)


_ERROR_RULES = (
    (r"permissionerror|permission denied|access denied|access is denied|erisim engellendi|erisim reddedildi|0x80070005",
     "Erişim reddedildi. Hesabınızın ilgili dosya ya da klasör için yetkisini kontrol edin."),
    (r"modulenotfounderror|no module named|cannot find module",
     "Bir yazılım modülü bulunamadı. Projenin doğru ortamda açıldığını ve bağımlılıklarını kontrol edin."),
    (r"modulenotfounderror|no module named|cannot find module",
     "Bir bağımlılık eksik. Etkin çalışma ortamı ve proje bağımlılık listesini karşılaştırın."),
    (r"connection refused|econnrefused|0x80072efd",
     "Bağlantı reddedildi. Sunucunun çalıştığını, adresini ve portunu kontrol edin."),
    (r"out of memory|cuda error|memoryerror",
     "Bellek yetersiz olabilir. Küçük bir model veya daha kısa bağlam deneyin."),
    (r"filenotfounderror|no such file|file not found|dosya bulunamadi|0x80070002",
     "Dosya bulunamadı. Adı, klasörü ve varsa bağlı sürücüyü kontrol edin."),
    (r"syntaxerror|syntax error|unexpected token|soz dizimi hatasi",
     "Kodun söz diziminde sorun var. İşaretlenen satırı ve önceki satırdaki parantezleri kontrol edin."),
    (r"disk full|no space left|diskte yeterli alan yok|0x80070070",
     "Sürücüde boş alan yetersiz. Hedef sürücünün kullanılabilir alanını kontrol edin."),
    (r"err connection|err name not resolved|connection refused|timed out|zaman asimi|baglanti hatasi",
     "Bağlantı kurulamadı veya zaman aşımına uğradı. Ağ bağlantısını ve sunucu adresini kontrol edin."),
    (r"\b404 (?:not found|sayfa)|sayfa bulunamadi",
     "İstenen sayfa bulunamadı. Bağlantı değişmiş olabilir, adresi kontrol edin."),
    (r"\b(?:error|hata|hatasi|failed|basarisiz|exception|traceback|[a-z]+error)\b|\b0x8[0-9a-f]{7}\b",
     "Olası bir hata iletisi var. Hata kodu ve ilk açıklama satırı sorunun kaynağını daraltabilir."),
)


def error_advice(lines: list[ocr.OcrLine]) -> str:
    rows = [" ".join(normalize(line.text).split()) for line in lines]
    text = "\n".join(row for row in rows if not re.search(
        r"\b(?:no errors?|0 (?:errors?|hata)|hata yok|hata bulunamadi|hatasiz)\b", row))
    return next((advice for pattern, advice in _ERROR_RULES if re.search(pattern, text)), "")


def _explain(lines: list[ocr.OcrLine]) -> str:
    if not lines:
        return "Metin okunamadı. Alanı büyütün veya Windows OCR dil paketini kontrol edin."
    text = normalize(" ".join(line.text for line in lines))
    if re.search(r"\b(parola|sifre|password|oturum ac|sign in)\b", text):
        return "Bir oturum açma alanı görünüyor. Parolanızı paylaşmadan önce uygulamanın adresini kontrol edin."
    if re.search(r"\b(iptal|cancel)\b", text) and re.search(r"\b(tamam|evet|ok|yes|kaydet|sil)\b", text):
        return "Bir onay penceresi görünüyor. İptal seçeneği, işlemi onaylamadan pencereyi kapatır."
    if re.search(r"\b(yukleniyor|indiriliyor|installing|downloading|loading)\b", text):
        return "Bir yükleme veya indirme işlemi sürüyor. İlerleme göstergesi işlemin durumunu bildirir."
    return f"{len(lines)} satır metin algılandı. İlk satırlar aşağıda."


class ContextAssist:
    def __init__(self, data_dir: Path, notify, confirm=None):
        self._profile_path = Path(data_dir) / "voice-profile.json"
        try:
            data = json.loads(self._profile_path.read_text(encoding="utf-8"))
            dialogue.profile = dialogue.VoiceProfile(**data)
        except (OSError, ValueError, TypeError):
            dialogue.profile = dialogue.VoiceProfile()
        self._notify = notify
        self._confirm = confirm or (lambda _question: False)
        self._reg = None
        self._lock = threading.RLock()
        self._scanning = threading.Lock()
        self._enabled = self._live = self._share = False
        self._revision = 0
        self._closed = False
        self._reset()

    def _reset(self):
        self._revision += 1
        self._last = {}
        self._fingerprint = None
        self._alert = None
        self._next = 0.0

    def close(self):
        with self._lock:
            self._closed = True
            self._enabled = self._live = self._share = False
            self._reset()
            dialogue.playback.clear()

    @staticmethod
    def voice_start():
        dialogue.timings.start()

    @staticmethod
    def voice_token():
        dialogue.timings.mark("first")

    @staticmethod
    def voice_complete():
        dialogue.timings.mark("complete")

    def _status(self, message="", ok=True, **extra):
        with self._lock:
            return dict(ok=ok, message=message, enabled=self._enabled, live=self._live,
                        share=self._share, last=self._last.copy(), profile=asdict(dialogue.profile),
                        timings=dialogue.timings.snapshot(), **extra)

    def _configure(self, payload):
        if not payload or any(k not in ("enabled", "live", "share") or not isinstance(v, bool)
                              for k, v in payload.items()):
            raise ValueError("Geçersiz ekran izni.")
        with self._lock:
            if self._closed:
                return self._status(_DISABLED, False)
            self._enabled = payload.get("enabled", self._enabled)
            self._live = self._enabled and payload.get("live", self._live)
            self._share = self._enabled and payload.get("share", self._share)
            self._reset()
            return self._status()

    def _save_profile(self, payload):
        with self._lock:
            try:
                updated = dialogue.VoiceProfile(**{**asdict(dialogue.profile), **payload})
            except TypeError:
                raise ValueError("Geçersiz ses ayarı.") from None
            self._profile_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._profile_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(asdict(updated)), encoding="utf-8")
            tmp.replace(self._profile_path)
            dialogue.profile = updated
            if not updated.echo:
                dialogue.playback.clear()
            return self._status("Ses ayarları kaydedildi.")

    def _require(self, revision):
        if not self._enabled or self._revision != revision:
            raise ValueError("Ekran izni değişti. İşlem durduruldu.")

    def _read(self, win, box, revision, live=False):
        self._require(revision)
        if _window() != win:
            raise ValueError("Öndeki pencere değişti. Yeniden deneyin.")
        self._require(revision)
        with _capture(box) as image:
            self._require(revision)
            if _window() != win:
                raise ValueError("Öndeki pencere değişti. Yeniden deneyin.")
            if live:
                thumb = image.resize((192, 108)).convert("L")
                fingerprint = win.hwnd, box, hashlib.blake2s(thumb.tobytes()).digest()
                if fingerprint == self._fingerprint:
                    return None
            self._require(revision)
            lines = ocr.recognize_image(image, origin=box[:2], screen_size=box[2:])
        with self._lock:
            self._require(revision)
            if live:
                self._fingerprint = fingerprint if lines else None
        return lines

    def _highlight(self, win, target, revision):
        target = target.strip()
        if len(target) < 2 or len(target) > 120:
            raise ValueError("İşaretlenecek düğmenin adını girin.")
        self._require(revision)
        try:
            match = vision.best_element(vision.uia_elements(win.hwnd), target)
        except Exception:
            match = None
        if match:
            rect = match.rect
        else:
            row = ocr.find_text(self._read(win, win.box, revision), target)
            if not row:
                return self._status("Öğe bulunamadı. Görünen etiketini deneyin.", False)
            rect = row[1]
        left, top, right, bottom = rect
        bounds = vision.clamp_box((left - 7, top - 7, right - left + 14, bottom - top + 14), win.box)
        self._require(revision)
        if not bounds or _window() != win:
            raise ValueError("Pencere değişti veya öğe görünür alanın dışında.")
        _overlay(bounds, False)
        return self._status("Öğeyi işaretledim. Tıklama yapılmadı.")

    def _inspect(self, action, payload, revision):
        self._require(revision)
        win = _window()
        self._require(revision)
        info = {"app": win.label, "commands": win.commands}
        excerpt = ""
        new_alert = False
        if action == "highlight":
            return self._highlight(win, str(payload.get("target") or ""), revision)
        if action in ("select", "inspect", "live"):
            box = win.box
            if action == "select":
                box = _overlay(box, True)
                if not box:
                    return self._status("Alan seçilmedi.", False)
            lines = self._read(win, box, revision, live=action == "live")
            if lines is None:
                return self._status()
            error = error_advice(lines)
            info["error"] = error
            if action == "live":
                info["result"] = error or ("Hata algılanmadı." if lines else "Metin okunamadı.")
            else:
                info["result"] = error or _explain(lines)
                # Yalnızca istek üzerine HUD'a döner, duruma veya diske yazılmaz.
                excerpt = "\n".join(row.text for row in lines[:12])[:800]
        with self._lock:
            self._require(revision)
            self._last = info
            if action == "live":
                key = (win.hwnd, error) if error else None
                new_alert = key and self._alert != key
                self._alert = key
            else:
                self._fingerprint = None
                return self._status(excerpt=excerpt)
        if new_alert and self._revision == revision:
            self._notify("Ekranda olası bir hata", error)
        return self._status()

    def action(self, action: str, payload=None):
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            return self._status("Geçersiz seçenekler.", False)
        try:
            if action == "status":
                return self._status()
            if action == "configure":
                return self._configure(payload)
            if action == "profile":
                return self._save_profile(payload)
            if action not in ("app", "select", "inspect", "highlight"):
                return self._status("Geçersiz ekran işlemi.", False)
            with self._lock:
                if not self._enabled:
                    return self._status(_DISABLED, False)
                revision = self._revision
            with self._scanning:
                return self._inspect(action, payload, revision)
        except ValueError as exc:
            return self._status(str(exc), False)
        except Exception:
            message = "Ses ayarları kaydedilemedi." if action == "profile" else "Pencere okunamadı. Hedefi öne getirip yeniden deneyin."
            return self._status(message, False)

    def check_once(self):
        """Periyodik çağıran iş parçacığını OCR sırasında bekletmez."""
        with self._lock:
            if not self._live or time.monotonic() < self._next or not self._scanning.acquire(False):
                return
            revision = self._revision
            self._next = time.monotonic() + 6

        def work():
            try:
                self._inspect("live", {}, revision)
            except Exception:
                with self._lock:
                    if self._revision == revision:
                        self._last = {"result": "Etkin pencere okunamadı."}
                        self._fingerprint = None
            finally:
                self._scanning.release()

        threading.Thread(target=work, name="screen-assist", daemon=True).start()

    def context(self, command: str) -> str:
        """Modele yalnızca sabit listeden uygulama ve komut adları gider."""
        revision = self._revision
        if not self._share or not command.strip():
            return ""
        try:
            win = _window()
            if self._revision == revision and win.commands:
                return f"Öndeki uygulama {win.label}. Kullanılabilir komutlar: {', '.join(win.commands)}.\n"
        except Exception:
            pass
        return ""

    def _tool_highlight(self, target: str):
        if not self._share:
            return "Ekran yardımı için model erişimi kapalı."
        return self.action("highlight", {"target": target})["message"]

    def register(self, reg: Registry):
        self._reg = reg
        reg.add(Tool("highlight_ui_target",
                     "Kullanıcı istediğinde etkin penceredeki bir etiketi geçici olarak işaretler. Tıklamaz.",
                     schema({"target": {"type": "string"}}), self._tool_highlight))

    def _shortcut(self, win: Window, keys: str, revision: int) -> str:
        """Onay veya girdi kilidi beklenirken odağın değişmediğini doğrula."""
        reg = self._reg
        tool = reg.get("press_keys") if reg else None
        if not win.focused or not tool:
            return f"{win.label} penceresini öne getirip yeniden söyleyin. Kısayol {keys}."

        def press_if_focused(keys):
            current = _window() if self._revision == revision else None
            if current != win or self._revision != revision:
                return "Pencere veya izin değişti. Kısayol gönderilmedi."
            return tool.func(keys=keys)

        # Yalnızca bu çağrı için işlevi sınırla. Paylaşılan araca dokunma.
        scoped = Registry()
        scoped.policy_check = reg.policy_check
        scoped.on_input = reg.on_input
        scoped.before_tool = reg.before_tool
        scoped.after_tool = reg.after_tool
        scoped.add(replace(tool, func=press_if_focused))
        self._require(revision)
        return scoped.execute("press_keys", {"keys": keys}, self._confirm)

    def local_reply(self, command: str) -> str | None:
        """Sadece yerel olarak karşılanan kısa komutlar. Ekran metni konuşma günlüğüne gitmez."""
        query = " ".join(normalize(command).split())
        if query in ("ekran takibini kapat", "ekran yardimini kapat"):
            self._configure({"enabled": False})
            return "Ekran yardımını kapattım."
        if query in ("hangi uygulama acik", "bu uygulamanin komutlari", "burada ne yapabilirim"):
            res = self.action("app")
            if not res["ok"]:
                return res["message"]
            win = res["last"]
            actions = ", ".join(win["commands"]) or "Kayıtlı komut yok"
            return f"{win['app']}. {actions}."
        if query in ("ekrandaki hatayi acikla", "ekrandaki hata ne", "alan sec ve acikla", "secilen alani acikla"):
            select = "alan" in query
            res = self.action("select" if select else "inspect")
            if not res["ok"]:
                return res["message"]
            if not select and res["excerpt"]:
                return res["last"].get("error") or "Okunabilen metinde belirgin bir hata bulamadım."
            return res["last"]["result"].replace("İlk satırlar aşağıda.", "Ayrıntıları görmek için panelden alanı seçin.")
        match = re.fullmatch(r"(?:ekranda\s+)?(.{2,120}?)\s+i[şs]aretle[.!?]?", command.strip(), re.I)
        if match and (query.startswith("ekranda ") or "dugme" in query or "buton" in query):
            target = re.sub(r"\s+(d[üu][ğg]mesini|butonunu)$", "", match[1], flags=re.I)
            return self.action("highlight", {"target": target})["message"]
        if query.startswith("burada "):
            name = query.removeprefix("burada ")
            if not any(name == normalize(cmd) for commands in _COMMANDS.values() for cmd in commands):
                return None
            if not self._enabled:
                return _DISABLED
            try:
                revision = self._revision
                win = _window()
                keys = next((v for k, v in win.commands.items() if normalize(k) == name), None)
                if not keys:
                    return "Bu uygulamada böyle bir komut tanımlı değil."
                return self._shortcut(win, keys, revision)
            except Exception:
                return "Etkin pencere doğrulanamadı."
        return None

"""Sık kullanılan net Türkçe komutlar için sıfır gecikmeli hızlı yönlendirici (LLM atlanır)."""
from __future__ import annotations

import json
import re
import threading
from collections import OrderedDict
from typing import Any, Callable

from zyros import safety
from zyros.brain.base import EventSink
from zyros.tools.registry import Registry
from zyros.voice.wake import normalize

FastMatch = tuple[str, dict[str, Any], Callable[[str], str]]

# Yalnızca sabit komutların eşleşmesini tut. Araç çıktısı, kullanıcıya özel
# hatırlatıcı metni ve arama sorgusu saklanmaz. Her çalıştırmada onay yeniden alınır.
_CACHE: OrderedDict[str, FastMatch] = OrderedDict()
_CACHE_LIMIT = 128
_CACHE_LOCK = threading.Lock()
_hits = 0


def cache_stats() -> dict[str, int]:
    with _CACHE_LOCK:
        return {"size": len(_CACHE), "hits": _hits, "limit": _CACHE_LIMIT}


def _system_summary(out: str) -> str:
    try:
        data = json.loads(out)
        return f"İşlemci kullanımı yüzde {data['cpu_yüzde']}, bellek kullanımı yüzde {data['ram_yüzde']}."
    except (ValueError, KeyError, TypeError):
        return out


_APP_NAMES = {
    "not defterini ac": "notepad", "not defteri ac": "notepad",
    "hesap makinesini ac": "calc", "hesap makinesi ac": "calc",
    "dosya gezginini ac": "explorer", "dosya gezgini ac": "explorer",
    "chrome ac": "chrome", "chrome u ac": "chrome", "spotify ac": "spotify",
    "spotify i ac": "spotify", "spotifyi ac": "spotify", "open spotify": "spotify", "discord ac": "discord",
}

_TIME_EXACT = {
    "saat kac",
    "saat kacta",
    "saat kacti",
    "bugun gunlerden ne",
    "bugun ayin kaci",
    "tarih ne",
    "bugunun tarihi",
    "bugunun tarihi ne",
    "simdi saat kac",
    "saat kac oldu",
    "saat kac simdi",
    "saat kac acaba",
    "bugun hangi gun",
    "tarihi soyle",
    "saati soyle",
}
_MULTI_WORDS = (" ve ", " sonra ", " ardindan ", " ayrica ")
_VOL_RE = re.compile(r"^(?:sesi|ses seviyesini)\s+(?:yuzde\s+)?(\d{1,3})\s*(?:yap|ayarla|cevir|getir)?$")
_BRIGHT_RE = re.compile(r"^(?:ekran )?parlakligi(?:ni)? (?:yuzde )?(\d{1,3}) ?(?:yap|ayarla|getir)$")
_SPOTIFY_PREFIX_RE = re.compile(
    r"^spotify(?:[' ]?(?:dan?|tan?))?\s+(.+?)"
    r"(?:\s+(?:şarkısını|sarkisini|parçasını|parcasini|çalma listesini|calma listesini|albümünü|albumunu))?"
    r"\s+(?:aç|ac|çal|cal|başlat|baslat|oynat)$",
    re.I,
)
_SPOTIFY_SONG_RE = re.compile(
    r"^(.+?)\s+(?:şarkısını|sarkisini|parçasını|parcasini)\s+(?:aç|ac|çal|cal|başlat|baslat|oynat)$",
    re.I,
)
_REMINDER_RE = re.compile(
    r"^(\d+)\s+(dakika|dk|saniye|sn)\s+sonra\s+(.+?)(?:\s+diye)?\s+"
    r"(?:hatırlat|hatirlat|hatırlatıcı kur|hatirlatici kur|alarm kur)$",
    re.I,
)
_POSSESSIVE_RE = re.compile(r"['’](?:tan|ten|dan|den|ın|in|un|ün|nın|nin|nun|nün|y?[ıiuü]$)\b", re.I)


def _clean_spotify_query(raw: str) -> str:
    cleaned = _POSSESSIVE_RE.sub("", raw).strip(" \"'.,!?")
    return re.sub(r"\s+", " ", cleaned)


def match_command(command: str) -> FastMatch | None:
    """Tek niyetli net komut eşleşirse (araç_adı, argümanlar, yanıt_biçimleyici) döndürür."""
    global _hits
    raw = (command or "").strip().strip(".,!?")
    if not raw or len(raw) > 512:
        return None
    norm = " ".join(normalize(raw).split())
    if not norm or len(norm.split()) > 14:
        return None
    with _CACHE_LOCK:
        if norm in _CACHE:
            _hits += 1
            _CACHE.move_to_end(norm)
            name, args, formatter = _CACHE[norm]
            return name, args.copy(), formatter

    # Preserve operators and the exact payload before normalized command lookup.
    calc = re.fullmatch(
        r"(?:(?:hesap makinesiyle|hesapla)\s+)?(-?\d{1,15})\s*"
        r"([+*/×-]|çarpı|artı|eksi|bölü)\s*(-?\d{1,15})"
        r"(?:\s+(?:hesapla|kaç eder))?(?:\?\s*hesaplama aracını kullan)?", raw, re.I)
    if calc and not re.fullmatch(r"\d+[-/]\d+", raw):
        left, op, right = calc.groups()
        op = {"çarpı": "*", "×": "*", "artı": "+", "eksi": "-", "bölü": "/"}.get(op.lower(), op)
        return ("skill_hesap_birim_donustur", {"action": "calc", "expression": left + op + right}, str)
    encode = re.fullmatch(
        r"(?:veri dönüştürücü ile )?(.+?) metnini base64 (?:kodla|ile kodla)", raw, re.I)
    if encode:
        return ("skill_veri_donusturucu", {"action": "encode", "algo": "base64", "text": encode[1]}, str)

    m_rem = _REMINDER_RE.match(raw)
    if m_rem:
        amount = int(m_rem.group(1))
        unit = m_rem.group(2).lower()
        msg = m_rem.group(3).strip(" \"'.,!?")
        if msg and 1 <= amount <= 1440:
            args: dict[str, Any] = {
                "action": "set",
                "message": msg,
                "minutes": amount if unit in ("dakika", "dk") else 0,
                "seconds": amount if unit in ("saniye", "sn") else 0,
            }
            return ("skill_hatirlatici_kur", args, lambda out: out)

    if any(sep in f" {norm} " for sep in _MULTI_WORDS):
        return None

    result = _fixed_command(norm)
    if result:
        name, args, formatter = result
        with _CACHE_LOCK:
            _CACHE[norm] = result
            if len(_CACHE) > _CACHE_LIMIT:
                _CACHE.popitem(last=False)
        return name, args.copy(), formatter

    raw = raw.replace("’", "'")
    m_sp = (_SPOTIFY_PREFIX_RE.match(raw) or _SPOTIFY_SONG_RE.match(raw)
            or re.fullmatch(r"play\s+(.+?)\s+on spotify", raw, re.I)
            or re.fullmatch(r"spotify[, ]+play\s+(.+)", raw, re.I)
            or re.fullmatch(r"(.+?)\s+spotify(?:'?(?:da|dan|ta|tan))?\s+(?:çal|cal|oynat|aç|ac)", raw, re.I))
    if m_sp:
        query = _clean_spotify_query(m_sp.group(1))
        if re.match(r"^(?:spotify[, ]+)?play\s", raw, re.I):
            # Spotify reports the title and artist separately, without "by".
            query = re.sub(r"\s+by\s+(?=\S)", " ", query, count=1, flags=re.I)
        if query and "youtube" not in normalize(query):
            return ("skill_spotify_play", {"query": query}, lambda out: out)
    return None


def _fixed_command(norm: str) -> FastMatch | None:
    if norm in {"pil durumu", "pil bilgisi", "sistem sagligi aracindan pil bilgilerini getir"}:
        return ("skill_sistem_saglik", {"section": "battery"}, str)
    if norm in _TIME_EXACT:
        return ("get_datetime", {}, lambda out: f"{out}.")

    controls = {
        "pause": ("duraklat", "durdur", "muzigi durdur", "pause"),
        "resume": ("devam et", "devam ettir", "muzige devam et", "resume"),
        "next": ("sonraki", "sonraki sarki", "sarkiyi gec", "next", "next track"),
        "prev": ("onceki", "onceki sarki", "previous", "previous track"),
        "now_playing": ("ne caliyor", "su an ne caliyor", "now playing"),
        "shuffle": ("karistir", "karisik calmayi degistir", "shuffle", "toggle shuffle"),
        "repeat": ("tekrar modunu degistir", "repeat", "toggle repeat"),
    }
    for action, phrases in controls.items():
        if any(norm in ("spotify " + p, "spotify da " + p, "spotifyda " + p, "spotify i " + p,
                        "spotifyi " + p, p + " spotify", p + " on spotify") for p in phrases):
            return ("skill_spotify_play", {"action": action}, lambda out: out)
    if norm in _APP_NAMES:
        return ("open_app", {"name": _APP_NAMES[norm]}, lambda out: out)
    if norm in {"sistem durumu", "sistem durumunu goster", "sistem bilgisi", "sistem bilgilerini goster"}:
        return ("system_info", {}, _system_summary)
    if norm in {"hatirlaticilari listele", "hatirlaticilarimi goster", "hatirlaticilarimi listele"}:
        return ("skill_hatirlatici_kur", {"action": "list"}, lambda out: out)
    if norm in {"pomodoro durumu", "pomodoro ne kadar kaldi"}:
        return ("skill_pomodoro_odak", {"action": "status"}, lambda out: out)
    if norm in {"koyu temaya gec", "acik temaya gec"}:
        return ("skill_ekran_parlaklik", {"theme": "dark" if norm.startswith("koyu") else "light"}, lambda out: out)
    m_bright = _BRIGHT_RE.match(norm)
    if m_bright and int(m_bright.group(1)) <= 100:
        return ("skill_ekran_parlaklik", {"brightness": int(m_bright.group(1))}, lambda out: out)

    if norm in {"sesi kapat", "sesi sifirla"}:
        return ("set_volume", {"percent": 0}, lambda _o: "Ses seviyesini yüzde 0 yaptım.")
    if norm in {"sesi fulle", "sesi tamamen ac", "sesi en yuksege al"}:
        return ("set_volume", {"percent": 100}, lambda _o: "Ses seviyesini yüzde 100 yaptım.")
    m_vol = _VOL_RE.match(norm)
    if m_vol:
        pct = max(0, min(int(m_vol.group(1)), 100))
        return ("set_volume", {"percent": pct}, lambda _o, p=pct: f"Ses seviyesini yüzde {p} yaptım.")

    if norm in {"muzigi durdur", "muzigi duraklat", "sarkiyi durdur", "sarkiyi duraklat", "medyayi durdur", "medyayi duraklat"}:
        return ("media_key", {"action": "duraklat"}, lambda _o: "Müziği duraklattım.")
    if norm in {"muzigi oynat", "muzigi baslat", "muzigi devam et", "muzigi devam ettir", "sarkiyi devam ettir", "sarkiyi oynat"}:
        return ("media_key", {"action": "oynat"}, lambda _o: "Müziği devam ettiriyorum.")
    if norm in {"sonraki sarki", "sonraki parca", "sarkiyi gec", "sarkiyi degistir", "sarkiyi atla"}:
        return ("media_key", {"action": "sonraki"}, lambda _o: "Sonraki şarkıya geçtim.")
    if norm in {"onceki sarki", "onceki parca"}:
        return ("media_key", {"action": "onceki"}, lambda _o: "Önceki şarkıya döndüm.")
    if norm in {"sesi sessize al", "sessize al"}:
        return ("media_key", {"action": "sessiz"}, lambda _o: "Sesi sessize aldım.")

    if norm in {"ekrani kilitle", "bilgisayari kilitle", "oturumu kilitle"}:
        return ("lock_screen", {}, lambda _o: "Ekranı kilitledim.")

    return None


def try_fastpath(command: str, registry: Registry, emit: EventSink, confirm: safety.Confirmer) -> str | None:
    """Hızlı yol eşleşir ve araç kayıtlıysa doğrudan çalıştırıp yanıtı döndürür."""
    hit = match_command(command)
    if hit is None:
        return None
    tool_name, args, formatter = hit
    if registry.get(tool_name) is None:
        return None
    emit("tool", {"name": tool_name, "args": args})
    out = registry.execute(tool_name, args, confirm)
    emit("tool_result", {"name": tool_name, "result": out[:400]})
    if "PLAN_MODU_ENGELI" in out:
        return None
    from zyros.tasks import failure
    if failure(out) or out.startswith("HATA") or "ONAYLAMADI" in out:
        return out
    return formatter(out)

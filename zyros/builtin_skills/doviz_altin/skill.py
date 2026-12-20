"""TCMB döviz kurları, altın/gümüş çeşitleri, kripto fiyatları (24s değişim), çapraz çevirici ve önbellek."""
from __future__ import annotations

import json
import os
from pathlib import Path
import xml.etree.ElementTree as ET

import ssl

import httpx

DEFAULT_CODES = ("USD", "EUR", "GBP", "CHF")
CRYPTO_CODES = {"BTC", "ETH", "SOL", "AVAX", "XRP", "BNB", "DOGE", "ADA", "TON", "TRX", "LINK", "DOT", "POL", "USDT"}
ALIASES = {
    "DOLAR": "USD", "USD": "USD", "AMERIKAN DOLARI": "USD",
    "EURO": "EUR", "AVRO": "EUR", "EUR": "EUR",
    "STERLIN": "GBP", "STERLİN": "GBP", "POUND": "GBP", "GBP": "GBP",
    "FRANK": "CHF", "CHF": "CHF",
    "TL": "TRY", "LIRA": "TRY", "LİRA": "TRY", "TRY": "TRY",
    "GRAM": "GRAM", "ALTIN": "GRAM", "GRAM ALTIN": "GRAM", "GA": "GRAM",
    "CEYREK": "CEYREK", "ÇEYREK": "CEYREK",
    "YARIM": "YARIM",
    "TAM": "TAM",
    "CUMHURIYET": "CUMHURIYET", "CUMHURİYET": "CUMHURIYET",
    "GUMUS": "XAG", "GÜMÜŞ": "XAG", "XAG": "XAG",
    "BITCOIN": "BTC", "BİTCOİN": "BTC", "ETHEREUM": "ETH", "SOLANA": "SOL",
}
GOLD_KEYS = (
    ("gram-altin", "Gram Altın", "GRAM"),
    ("ceyrek-altin", "Çeyrek Altın", "CEYREK"),
    ("yarim-altin", "Yarım Altın", "YARIM"),
    ("tam-altin", "Tam Altın", "TAM"),
    ("cumhuriyet-altini", "Cumhuriyet Altını", "CUMHURIYET"),
    ("gumus", "Gümüş (Gram)", "XAG"),
)


def _norm_code(raw: str) -> str:
    k = (raw or "").strip().upper()
    return ALIASES.get(k, k)


def _num(val: object) -> float | None:
    if val is None:
        return None
    s = str(val).strip().replace("TL", "").replace("$", "").strip()
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _cache_path() -> Path:
    root = Path(os.environ.get("ZYROS_DATA_DIR") or Path.home() / ".zyros")
    root.mkdir(parents=True, exist_ok=True)
    return root / "fx_cache.json"


def _save_cache(tarih: str, rates: dict[str, tuple[str, str]]) -> None:
    try:
        p = _cache_path()
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"tarih": tarih, "rates": rates}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)
    except OSError:
        pass


def _load_cache() -> tuple[str, dict[str, tuple[str, str]]]:
    p = _cache_path()
    if not p.is_file():
        return "", {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return str(data.get("tarih", "")), {k: tuple(v) for k, v in (data.get("rates") or {}).items()}
    except Exception:
        return "", {}


def _tcmb_rates() -> tuple[str, dict[str, tuple[str, str]]]:
    resp = httpx.get("https://www.tcmb.gov.tr/kurlar/today.xml", verify=ssl.create_default_context(), timeout=10)
    resp.raise_for_status()
    root = ET.fromstring(resp.text)
    tarih = root.attrib.get("Tarih", "")
    rates: dict[str, tuple[str, str]] = {}
    for cur in root.findall("Currency"):
        code = cur.attrib.get("CurrencyCode", "")
        buying = (cur.findtext("ForexBuying") or "").strip()
        selling = (cur.findtext("ForexSelling") or "").strip()
        if code and (buying or selling):
            rates[code] = (buying, selling)
    if rates:
        _save_cache(tarih, rates)
    return tarih, rates


def _gold_data(usd_sell: float | None) -> tuple[list[str], dict[str, float]]:
    lines: list[str] = []
    values_try: dict[str, float] = {}
    try:
        r = httpx.get(
            "https://finans.truncgil.com/today.json",
            verify=ssl.create_default_context(), timeout=8,
            headers={"User-Agent": "Mozilla/5.0 Zyros/1.0"},
        )
        r.raise_for_status()
        data = r.json()
        for key, label, code in GOLD_KEYS:
            item = data.get(key)
            if isinstance(item, dict):
                alis = item.get("Alış") or item.get("Buying") or "—"
                satis = item.get("Satış") or item.get("Selling") or "—"
                lines.append(f"{label}: Alış {alis} TL / Satış {satis} TL")
                v = _num(satis) or _num(alis)
                if v:
                    values_try[code] = v
        if lines:
            return lines, values_try
    except Exception:
        pass

    if usd_sell:
        for sym, label, code in (("XAU", "Gram Altın", "GRAM"), ("XAG", "Gümüş (Gram)", "XAG")):
            try:
                r = httpx.get(f"https://api.gold-api.com/price/{sym}", verify=ssl.create_default_context(), timeout=8)
                r.raise_for_status()
                ons = float(r.json().get("price", 0))
                if ons > 0:
                    gram_tl = (ons / 31.1034768) * usd_sell
                    values_try[code] = gram_tl
                    lines.append(f"{label} (yaklaşık): {gram_tl:.2f} TL (Ons ${ons:.2f})")
            except Exception:
                pass
    return lines, values_try


def _gold_prices(usd_sell: float | None) -> list[str]:
    lines, _ = _gold_data(usd_sell)
    return lines


def _crypto_prices(wanted: list[str], usd_sell: float | None) -> list[str]:
    lines: list[str] = []
    for code in wanted:
        if code not in CRYPTO_CODES:
            continue
        if code == "USDT":
            if usd_sell:
                lines.append(f"- USDT: $1.00 (~{usd_sell:,.2f} TL)")
            continue
        try:
            r = httpx.get(f"https://api.binance.com/api/v3/ticker/24hr?symbol={code}USDT", verify=ssl.create_default_context(), timeout=6)
            r.raise_for_status()
            payload = r.json()
            price_usd = float(payload["lastPrice"])
            chg = float(payload.get("priceChangePercent", 0))
            tl_part = f" (~{price_usd * usd_sell:,.0f} TL)" if usd_sell else ""
            lines.append(f"- {code}: ${price_usd:,.2f}{tl_part} ({chg:+.2f}% 24s)")
            continue
        except Exception:
            pass
        try:
            r = httpx.get(f"https://api.binance.com/api/v3/ticker/price?symbol={code}USDT", verify=ssl.create_default_context(), timeout=6)
            r.raise_for_status()
            price_usd = float(r.json()["price"])
            tl_part = f" (~{price_usd * usd_sell:,.0f} TL)" if usd_sell else ""
            lines.append(f"- {code}: ${price_usd:,.2f}{tl_part}")
        except Exception:
            continue
    return lines


def _crypto_usd_price(code: str) -> float | None:
    if code == "USDT":
        return 1.0
    if code not in CRYPTO_CODES:
        return None
    try:
        r = httpx.get(f"https://api.binance.com/api/v3/ticker/price?symbol={code}USDT", verify=ssl.create_default_context(), timeout=6)
        r.raise_for_status()
        return float(r.json()["price"])
    except Exception:
        return None


def _try_rate(code: str, rates: dict[str, tuple[str, str]], usd_sell: float | None, gold_vals: dict[str, float]) -> float | None:
    if code == "TRY":
        return 1.0
    if code in rates:
        raw = rates[code][1] or rates[code][0]
        return _num(raw)
    if code in gold_vals:
        return gold_vals[code]
    if code in CRYPTO_CODES and usd_sell:
        p = _crypto_usd_price(code)
        if p is not None:
            return p * usd_sell
    return None


def run(
    symbols: str = "",
    amount: float = 0,
    from_currency: str = "",
    to_currency: str = "TRY",
    action: str = "",
) -> str:
    act = (action or "").strip().lower()
    if symbols:
        wanted = [_norm_code(s) for s in symbols.split(",") if s.strip()]
    elif act == "crypto":
        wanted = ["BTC", "ETH", "SOL", "BNB", "XRP"]
    elif act == "all":
        wanted = [*DEFAULT_CODES, "BTC", "ETH", "SOL"]
    else:
        wanted = list(DEFAULT_CODES)

    lines: list[str] = []
    rates: dict[str, tuple[str, str]] = {}
    usd_sell: float | None = None
    tarih = ""
    from_cache = False

    try:
        tarih, rates = _tcmb_rates()
    except Exception:
        tarih, rates = _load_cache()
        from_cache = bool(rates)

    if "USD" in rates and rates["USD"][1]:
        usd_sell = _num(rates["USD"][1])

    if (amount and from_currency) or act == "convert":
        if not amount or not from_currency:
            return "HATA: Çeviri için amount ve from_currency verilmelidir."
        src = _norm_code(from_currency)
        dst = _norm_code(to_currency or "TRY")
        gold_vals: dict[str, float] = {}
        if src in ("GRAM", "CEYREK", "YARIM", "TAM", "CUMHURIYET", "XAG") or dst in ("GRAM", "CEYREK", "YARIM", "TAM", "CUMHURIYET", "XAG"):
            _, gold_vals = _gold_data(usd_sell)
        src_try = _try_rate(src, rates, usd_sell, gold_vals)
        dst_try = _try_rate(dst, rates, usd_sell, gold_vals)
        if src_try is None or dst_try is None:
            return f"HATA: TCMB kurlarında '{src}' veya '{dst}' bulunamadı."
        converted = float(amount) * (src_try / dst_try)
        suffix = f" (TCMB {tarih})" if tarih else ""
        return f"{amount:g} {src} = {converted:,.2f} {dst}{suffix}"

    if act != "crypto" and act != "gold":
        if rates:
            if tarih:
                cache_note = " [önbellek]" if from_cache else ""
                lines.append(f"TCMB Kurları ({tarih}{cache_note}):")
            for code in wanted:
                if code in rates:
                    b, s = rates[code]
                    lines.append(f"- {code}/TRY: Alış {b} / Satış {s}")
        else:
            lines.append("HATA: TCMB verisi alınamadı.")

    if act != "gold":
        lines.extend(_crypto_prices(wanted, usd_sell))
    if act in ("", "gold", "all"):
        lines.extend(_gold_prices(usd_sell))

    return "\n".join(lines) if lines else "HATA: Döviz ve altın verisi alınamadı."

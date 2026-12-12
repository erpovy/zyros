"""TCMB güncel döviz kurları (USD, EUR, GBP, CHF) ve altın fiyatlarını getirir."""
from __future__ import annotations

import xml.etree.ElementTree as ET

import httpx

DEFAULT_CODES = ("USD", "EUR", "GBP", "CHF")


def _tcmb_rates() -> tuple[str, dict[str, tuple[str, str]]]:
    resp = httpx.get("https://www.tcmb.gov.tr/kurlar/today.xml", timeout=10)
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
    return tarih, rates


def _gold_prices(usd_sell: float | None) -> list[str]:
    lines: list[str] = []
    try:
        r = httpx.get(
            "https://finans.truncgil.com/today.json",
            timeout=8,
            headers={"User-Agent": "Mozilla/5.0 Zyros/1.0"},
        )
        r.raise_for_status()
        data = r.json()
        for key, label in (("gram-altin", "Gram Altın"), ("ceyrek-altin", "Çeyrek Altın")):
            item = data.get(key)
            if isinstance(item, dict):
                alis = item.get("Alış") or item.get("Buying") or "—"
                satis = item.get("Satış") or item.get("Selling") or "—"
                lines.append(f"{label}: Alış {alis} TL / Satış {satis} TL")
        if lines:
            return lines
    except Exception:
        pass

    if usd_sell:
        try:
            r = httpx.get("https://api.gold-api.com/price/XAU", timeout=8)
            r.raise_for_status()
            ons = float(r.json().get("price", 0))
            if ons > 0:
                gram_tl = (ons / 31.1034768) * usd_sell
                lines.append(f"Gram Altın (yaklaşık): {gram_tl:.2f} TL (Ons ${ons:.2f})")
        except Exception:
            pass
    return lines


def run(symbols: str = "") -> str:
    wanted = [s.strip().upper() for s in symbols.split(",") if s.strip()] if symbols else list(DEFAULT_CODES)
    lines: list[str] = []
    usd_sell: float | None = None

    try:
        tarih, rates = _tcmb_rates()
        if tarih:
            lines.append(f"TCMB Kurları ({tarih}):")
        if "USD" in rates and rates["USD"][1]:
            try:
                usd_sell = float(rates["USD"][1].replace(",", "."))
            except ValueError:
                pass
        for code in wanted:
            if code in rates:
                b, s = rates[code]
                lines.append(f"- {code}/TRY: Alış {b} / Satış {s}")
    except Exception as exc:
        lines.append(f"TCMB verisi alınamadı ({type(exc).__name__}).")

    gold = _gold_prices(usd_sell)
    lines.extend(gold)
    return "\n".join(lines) if lines else "Döviz ve altın verisi alınamadı."

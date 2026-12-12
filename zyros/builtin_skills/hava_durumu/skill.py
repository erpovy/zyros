"""Open-Meteo API üzerinden ücretsiz anlık hava durumu ve 3 günlük tahmin getirir."""
from __future__ import annotations

import httpx

WMO_TR = {
    0: "Açık", 1: "Az bulutlu", 2: "Parçalı bulutlu", 3: "Çok bulutlu",
    45: "Sisli", 48: "Kırağılı sis", 51: "Hafif çisenti", 53: "Çisenti", 55: "Yoğun çisenti",
    61: "Hafif yağmurlu", 63: "Yağmurlu", 65: "Şiddetli yağmurlu",
    71: "Hafif karlı", 73: "Karlı", 75: "Yoğun karlı",
    80: "Sağanak yağışlı", 81: "Orta sağanak", 82: "Şiddetli sağanak",
    95: "Gök gürültülü fırtına", 96: "Dolu fırtınası", 99: "Şiddetli dolu fırtınası",
}


def run(city: str = "") -> str:
    q = (city or "").strip()
    if not q:
        return "HATA: Şehir belirtilmedi. Önce kullanıcıya hangi şehir için hava durumu istediğini sor."
    try:
        geo = httpx.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": q, "count": 1, "language": "tr", "format": "json"},
            timeout=10,
        )
        geo.raise_for_status()
        places = geo.json().get("results") or []
        if not places:
            return f"'{q}' için konum bulunamadı."
        p = places[0]
        fc = httpx.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": p["latitude"],
                "longitude": p["longitude"],
                "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "forecast_days": 3,
                "timezone": "auto",
            },
            timeout=10,
        )
        fc.raise_for_status()
        data = fc.json()
    except Exception as exc:
        return f"HATA: Hava durumu alınamadı ({type(exc).__name__})."

    cur = data.get("current") or {}
    desc = WMO_TR.get(cur.get("weather_code"), "Bilinmiyor")
    lines = [
        f"{p.get('name', q)} ({p.get('country', '')}): {desc}, {cur.get('temperature_2m')}°C "
        f"(hissedilen {cur.get('apparent_temperature')}°C), nem %{cur.get('relative_humidity_2m')}, "
        f"rüzgar {cur.get('wind_speed_10m')} km/s."
    ]
    daily = data.get("daily") or {}
    dates = daily.get("time") or []
    tmax = daily.get("temperature_2m_max") or []
    tmin = daily.get("temperature_2m_min") or []
    codes = daily.get("weather_code") or []
    rain = daily.get("precipitation_probability_max") or []
    for d, lo, hi, code, rp in zip(dates, tmin, tmax, codes, rain):
        lines.append(f"- {d}: {WMO_TR.get(code, '—')}, {lo}..{hi}°C, yağış ihtimali %{rp}")
    return "\n".join(lines)

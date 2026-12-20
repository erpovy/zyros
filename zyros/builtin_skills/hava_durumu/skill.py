"""Open-Meteo API üzerinden anlık hava durumu, 14 güne kadar günlük/saatlik tahmin, hava kalitesi ve öneri."""
from __future__ import annotations

import ssl

import httpx

WMO_TR = {
    0: "Açık", 1: "Az bulutlu", 2: "Parçalı bulutlu", 3: "Çok bulutlu",
    45: "Sisli", 48: "Kırağılı sis", 51: "Hafif çisenti", 53: "Çisenti", 55: "Yoğun çisenti",
    61: "Hafif yağmurlu", 63: "Yağmurlu", 65: "Şiddetli yağmurlu",
    71: "Hafif karlı", 73: "Karlı", 75: "Yoğun karlı",
    80: "Sağanak yağışlı", 81: "Orta sağanak", 82: "Şiddetli sağanak",
    95: "Gök gürültülü fırtına", 96: "Dolu fırtınası", 99: "Şiddetli dolu fırtınası",
}
_ASCII_TR = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")


def _wind_dir(deg: float | int | None) -> str:
    if deg is None:
        return ""
    dirs = ("K", "KD", "D", "GD", "G", "GB", "B", "KB")
    return dirs[int((float(deg) + 22.5) // 45) % 8]


def _advice(temp: float | None, rain_prob: float | None, wind: float | None, uv: float | None, code: int | None) -> str:
    tips: list[str] = []
    if code in (51, 53, 55, 61, 63, 65, 80, 81, 82, 95, 96, 99) or (rain_prob is not None and rain_prob >= 45):
        tips.append("Şemsiye alman iyi olur")
    if temp is not None:
        if temp <= 5:
            tips.append("kalın mont/kaban önerilir")
        elif temp <= 14:
            tips.append("ceket veya hırka uygun olur")
        elif temp >= 30:
            tips.append("ince kıyafet ve bol su önerilir")
    if wind is not None and wind >= 35:
        tips.append("rüzgar kuvvetli")
    if uv is not None and uv >= 6:
        tips.append("güneş gözlüğü/kremi faydalı olur")
    return ("Öneri: " + ", ".join(tips).capitalize() + ".") if tips else ""


def _aqi_label(aqi: float) -> str:
    if aqi <= 20:
        return "Çok İyi"
    if aqi <= 40:
        return "İyi"
    if aqi <= 60:
        return "Orta"
    if aqi <= 80:
        return "Hassas"
    return "Kötü"


def run(
    city: str = "",
    days: int = 3,
    hourly: bool = False,
    hourly_hours: int = 8,
    air_quality: bool = False,
) -> str:
    q = (city or "").strip()
    if not q:
        return "HATA: Şehir belirtilmedi. Önce kullanıcıya hangi şehir için hava durumu istediğini sor."
    forecast_days = max(1, min(int(days or 3), 14))
    hr_win = max(4, min(int(hourly_hours or 8), 24))
    try:
        geo = httpx.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": q, "count": 1, "language": "tr", "format": "json"},
            verify=ssl.create_default_context(), timeout=10,
        )
        geo.raise_for_status()
        places = geo.json().get("results") or []
        if not places and q.translate(_ASCII_TR) != q:
            geo2 = httpx.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": q.translate(_ASCII_TR), "count": 1, "language": "tr", "format": "json"},
                verify=ssl.create_default_context(), timeout=10,
            )
            geo2.raise_for_status()
            places = geo2.json().get("results") or []
        if not places:
            return f"'{q}' için konum bulunamadı."
        p = places[0]
        fc_params: dict[str, object] = {
            "latitude": p["latitude"],
            "longitude": p["longitude"],
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,wind_direction_10m,cloud_cover,surface_pressure,weather_code",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,uv_index_max,sunrise,sunset",
            "forecast_days": forecast_days,
            "timezone": "auto",
        }
        if hourly:
            fc_params["hourly"] = "temperature_2m,precipitation_probability,weather_code"
        fc = httpx.get("https://api.open-meteo.com/v1/forecast", params=fc_params, verify=ssl.create_default_context(), timeout=10)
        fc.raise_for_status()
        data = fc.json()
    except Exception as exc:
        return f"HATA: Hava durumu alınamadı ({type(exc).__name__})."

    cur = data.get("current") or {}
    desc = WMO_TR.get(cur.get("weather_code"), "Bilinmiyor")
    wdir = _wind_dir(cur.get("wind_direction_10m"))
    wdir_s = f" {wdir}" if wdir else ""
    extra_cur = []
    if cur.get("cloud_cover") is not None:
        extra_cur.append(f"bulut %{cur['cloud_cover']}")
    if cur.get("surface_pressure") is not None:
        extra_cur.append(f"{cur['surface_pressure']:.0f} hPa")
    extra_s = f" ({', '.join(extra_cur)})" if extra_cur else ""

    lines = [
        f"{p.get('name', q)} ({p.get('country', '')}): {desc}, {cur.get('temperature_2m')}°C "
        f"(hissedilen {cur.get('apparent_temperature')}°C), nem %{cur.get('relative_humidity_2m')}, "
        f"rüzgar {cur.get('wind_speed_10m')} km/s{wdir_s}{extra_s}."
    ]

    daily = data.get("daily") or {}
    times_d = daily.get("time") or []
    mins_d = daily.get("temperature_2m_min") or []
    maxs_d = daily.get("temperature_2m_max") or []
    codes_d = daily.get("weather_code") or []
    probs_d = daily.get("precipitation_probability_max") or []
    uvs_d = daily.get("uv_index_max") or []
    precs_d = daily.get("precipitation_sum") or []
    rises_d = daily.get("sunrise") or []
    sets_d = daily.get("sunset") or []

    for idx, (d, lo, hi, code, rp) in enumerate(zip(times_d, mins_d, maxs_d, codes_d, probs_d)):
        extras: list[str] = []
        if idx < len(precs_d) and precs_d[idx]:
            extras.append(f"{precs_d[idx]} mm")
        if idx < len(uvs_d) and uvs_d[idx] is not None:
            extras.append(f"UV {uvs_d[idx]:.0f}")
        if idx == 0 and idx < len(rises_d) and idx < len(sets_d):
            extras.append(f"gün {str(rises_d[0]).split('T')[-1][:5]}-{str(sets_d[0]).split('T')[-1][:5]}")
        tail = f" [{', '.join(extras)}]" if extras else ""
        lines.append(f"- {d}: {WMO_TR.get(code, '—')}, {lo}..{hi}°C, yağış ihtimali %{rp}{tail}")

    if hourly:
        hr = data.get("hourly") or {}
        times = hr.get("time") or []
        temps = hr.get("temperature_2m") or []
        probs = hr.get("precipitation_probability") or []
        hcodes = hr.get("weather_code") or []
        cur_time = str(cur.get("time") or "")
        start_idx = next((i for i, t in enumerate(times) if t >= cur_time), 0) if cur_time else 0
        slice_rows = list(zip(times, temps, probs, hcodes))[start_idx:start_idx + hr_win]
        if slice_rows:
            lines.append("Saatlik tahmin:")
            for t, temp, pr, code in slice_rows:
                hhmm = str(t).split("T")[-1][:5]
                lines.append(f"  {hhmm}: {WMO_TR.get(code, '—')}, {temp}°C, yağış %{pr}")

    if air_quality:
        try:
            aq = httpx.get(
                "https://air-quality-api.open-meteo.com/v1/air-quality",
                params={"latitude": p["latitude"], "longitude": p["longitude"], "current": "european_aqi,pm2_5,pm10"},
                verify=ssl.create_default_context(), timeout=8,
            )
            aq.raise_for_status()
            acur = aq.json().get("current") or {}
            if acur.get("european_aqi") is not None:
                aqi_v = float(acur["european_aqi"])
                lines.append(
                    f"Hava Kalitesi: AQI {aqi_v:.0f} ({_aqi_label(aqi_v)}), "
                    f"PM2.5 {acur.get('pm2_5', '—')} µg/m³, PM10 {acur.get('pm10', '—')} µg/m³"
                )
        except Exception:
            pass

    adv = _advice(
        cur.get("temperature_2m"),
        probs_d[0] if probs_d else None,
        cur.get("wind_speed_10m"),
        uvs_d[0] if uvs_d else None,
        cur.get("weather_code"),
    )
    if adv:
        lines.append(adv)
    return "\n".join(lines)

"""Home Assistant REST API üzerinden durum sorgusu ve sınırlı cihaz kontrolü."""
import os
import re
from urllib.parse import urlsplit

import httpx


def run(action: str = "", entity_id: str = "") -> str:
    if action not in ("status", "on", "off"):
        return "HATA: status, on veya off seçin."
    if entity_id and not re.fullmatch(r"[a-z][a-z0-9_]*\.[a-z0-9_]+", entity_id):
        return "HATA: Geçersiz cihaz kimliği."
    domain = entity_id.partition(".")[0]
    if action != "status" and domain not in {"light", "fan", "switch"}:
        return "HATA: Açma ve kapama için tek bir light, fan veya switch kimliği gerekli."
    base = os.getenv("ZYROS_HA_URL", "").rstrip("/")
    token = os.getenv("ZYROS_HA_TOKEN")
    if not base or not token:
        return "HATA: ZYROS_HA_URL ve ZYROS_HA_TOKEN ayarları gerekli. Bunları yerel ortamda tanımlayıp Zyros’u yeniden başlatın. Anahtarı sohbete yazmayın."
    try:
        url = urlsplit(base)
        if url.scheme not in ("https", "http") or not url.hostname or url.username or url.query or url.fragment:
            return "HATA: Home Assistant adresini kontrol edin."
        with httpx.Client(headers={"Authorization": f"Bearer {token}"}, timeout=8, trust_env=False) as client:
            if action == "status":
                url = base + "/api/states" + (f"/{entity_id}" if entity_id else "")
                data = client.get(url).raise_for_status().json()
                items = [data] if entity_id else data
                return "\n".join(f"{item['entity_id']} • {item['state']}" for item in items[:80]) or "Cihaz bulunamadı."
            client.post(f"{base}/api/services/{domain}/turn_{action}",
                        json={"entity_id": entity_id}).raise_for_status()
            return f"{entity_id} için {'açma' if action == 'on' else 'kapama'} komutu kabul edildi."
    except (ValueError, httpx.HTTPError, KeyError, TypeError) as exc:
        return f"HATA: Home Assistant yanıtı alınamadı ({type(exc).__name__})."

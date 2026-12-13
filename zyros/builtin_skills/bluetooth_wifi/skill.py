"""Wi-Fi ve Bluetooth durumunu gösterir, ağları tarar/bağlar ya da Windows ayar sayfalarını açar."""
from __future__ import annotations

import os
import re
import subprocess

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run_cmd(args: list[str], timeout: int = 15) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            args, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, creationflags=NO_WINDOW,
        )
        return proc.returncode, ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    except Exception as exc:
        return 1, str(exc)


def run(target: str = "status", action: str = "status", ssid: str = "") -> str:
    tgt = (target or "status").strip().lower()
    act = (action or "status").strip().lower()

    if act == "open_settings":
        if tgt == "bluetooth":
            os.startfile("ms-settings:bluetooth")
            return "Windows Bluetooth ayarları açıldı."
        if tgt == "wifi":
            os.startfile("ms-settings:network-wifi")
            return "Windows Wi-Fi ayarları açıldı."
        os.startfile("ms-settings:network")
        return "Windows Ağ ve İnternet ayarları açıldı."

    if act == "scan":
        _, out = _run_cmd(["netsh", "wlan", "show", "networks", "mode=bssid"])
        nets: list[str] = []
        cur_ssid = ""
        for line in out.splitlines():
            m_ssid = re.match(r"^\s*SSID\s+\d+\s*:\s*(.*)$", line, re.I)
            if m_ssid:
                cur_ssid = m_ssid.group(1).strip() or "(Gizli ağ)"
                continue
            m_sig = re.match(r"^\s*(?:Signal|Sinyal)\s*:\s*(.+)$", line, re.I)
            if m_sig and cur_ssid:
                nets.append(f"- {cur_ssid} ({m_sig.group(1).strip()})")
                cur_ssid = ""
                if len(nets) >= 12:
                    break
        return "Yakındaki Wi-Fi ağları:\n" + "\n".join(nets) if nets else (out[:500] or "Wi-Fi ağı taranamadı.")

    if act == "connect":
        name = (ssid or "").strip()
        if not name or any(ch in name for ch in ('"', "\n", "\r")):
            return "HATA: Geçerli bir Wi-Fi adı (ssid) belirtin."
        rc, out = _run_cmd(["netsh", "wlan", "connect", f"name={name}"])
        return out or (f"'{name}' ağına bağlanma isteği gönderildi." if rc == 0 else f"HATA: '{name}' ağına bağlanılamadı.")

    if act == "disconnect":
        rc, out = _run_cmd(["netsh", "wlan", "disconnect"])
        return out or ("Wi-Fi bağlantısı kesildi." if rc == 0 else "HATA: Wi-Fi bağlantısı kesilemedi.")

    sections: list[str] = []
    if tgt in ("status", "wifi"):
        _, wlan = _run_cmd(["netsh", "wlan", "show", "interfaces"])
        cur_ssid = ""
        state = ""
        signal = ""
        for line in wlan.splitlines():
            low = line.lower()
            if "ssid" in low and "bssid" not in low and ":" in line:
                cur_ssid = line.split(":", 1)[1].strip()
            elif ("state" in low or "durum" in low) and ":" in line:
                state = line.split(":", 1)[1].strip()
            elif ("signal" in low or "sinyal" in low) and ":" in line:
                signal = line.split(":", 1)[1].strip()
        if cur_ssid or state:
            sections.append(f"Wi-Fi: {state or 'Bilinmiyor'} | Ağ: {cur_ssid or 'Yok'} | Sinyal: {signal or '—'}")
        else:
            sections.append("Wi-Fi bağdaştırıcısı bulunamadı veya kablolu bağlantı kullanılıyor.")

    if tgt in ("status", "bluetooth"):
        _, bt = _run_cmd([
            "powershell", "-NoProfile", "-NonInteractive", "-Command",
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
            "Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | "
            "Where-Object Status -eq 'OK' | Select-Object -First 8 -ExpandProperty FriendlyName"
        ])
        devs = [line.strip() for line in bt.splitlines() if line.strip()]
        if devs:
            sections.append("Bluetooth (etkin aygıtlar): " + ", ".join(devs))
        else:
            sections.append("Bluetooth: Etkin aygıt bulunamadı veya kapalı.")

    return "\n".join(sections)

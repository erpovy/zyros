"""Wi-Fi ve Bluetooth durumunu gösterir veya Windows ayar sayfalarını açar."""
from __future__ import annotations

import os
import subprocess

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run_cmd(args: list[str], timeout: int = 15) -> str:
    try:
        proc = subprocess.run(
            args, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, creationflags=NO_WINDOW,
        )
        return (proc.stdout or "").strip()
    except Exception:
        return ""


def run(target: str = "status", action: str = "status") -> str:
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

    sections: list[str] = []
    if tgt in ("status", "wifi"):
        wlan = _run_cmd(["netsh", "wlan", "show", "interfaces"])
        ssid = ""
        state = ""
        signal = ""
        for line in wlan.splitlines():
            low = line.lower()
            if "ssid" in low and "bssid" not in low and ":" in line:
                ssid = line.split(":", 1)[1].strip()
            elif ("state" in low or "durum" in low) and ":" in line:
                state = line.split(":", 1)[1].strip()
            elif ("signal" in low or "sinyal" in low) and ":" in line:
                signal = line.split(":", 1)[1].strip()
        if ssid or state:
            sections.append(f"Wi-Fi: {state or 'Bilinmiyor'} | Ağ: {ssid or 'Yok'} | Sinyal: {signal or '—'}")
        else:
            sections.append("Wi-Fi bağdaştırıcısı bulunamadı veya kablolu bağlantı kullanılıyor.")

    if tgt in ("status", "bluetooth"):
        bt = _run_cmd([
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

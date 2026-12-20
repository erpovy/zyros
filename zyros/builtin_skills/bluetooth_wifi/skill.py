"""Wi-Fi ve Bluetooth durum, ağ tarama, profil/parola okuma, aygıt pil ve radyo kontrolü."""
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


def _ps(script: str, timeout: int = 15) -> tuple[int, str]:
    return _run_cmd(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", f"[Console]::OutputEncoding=[Text.Encoding]::UTF8; {script}"],
        timeout=timeout,
    )


def _parse_wifi_scan(raw: str) -> list[tuple[int, str, str, str]]:
    best: dict[str, tuple[int, str, str]] = {}
    cur_ssid = ""
    cur_auth = ""
    cur_sig = -1
    cur_chan = ""
    for line in raw.splitlines():
        m_ssid = re.match(r"^\s*SSID\s+\d+\s*:\s*(.*)$", line, re.I)
        if m_ssid:
            if cur_ssid and cur_sig >= 0:
                prev = best.get(cur_ssid)
                if not prev or cur_sig > prev[0]:
                    best[cur_ssid] = (cur_sig, cur_auth or "—", cur_chan)
            cur_ssid = m_ssid.group(1).strip() or "(Gizli ağ)"
            cur_auth, cur_sig, cur_chan = "", -1, ""
            continue
        m_auth = re.match(r"^\s*(?:Authentication|Kimlik Doğrulama)\s*:\s*(.+)$", line, re.I)
        if m_auth and cur_ssid:
            cur_auth = m_auth.group(1).strip()
            continue
        m_sig = re.match(r"^\s*(?:Signal|Sinyal)\s*:\s*(\d+)\s*%", line, re.I)
        if m_sig and cur_ssid:
            sig_val = int(m_sig.group(1))
            if sig_val > cur_sig:
                cur_sig = sig_val
            continue
        m_ch = re.match(r"^\s*(?:Channel|Kanal)\s*:\s*(\S+)", line, re.I)
        if m_ch and cur_ssid:
            cur_chan = m_ch.group(1).strip()
    if cur_ssid and cur_sig >= 0:
        prev = best.get(cur_ssid)
        if not prev or cur_sig > prev[0]:
            best[cur_ssid] = (cur_sig, cur_auth or "—", cur_chan)
    rows = [(sig, ssid, auth, ch) for ssid, (sig, auth, ch) in best.items()]
    rows.sort(key=lambda x: x[0], reverse=True)
    return rows


def _wifi_status_line() -> str:
    _, wlan = _run_cmd(["netsh", "wlan", "show", "interfaces"])
    fields: dict[str, str] = {}
    for line in wlan.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        kl = k.strip().lower()
        val = v.strip()
        if not val:
            continue
        if kl == "ssid":
            fields["ssid"] = val
        elif kl in ("state", "durum"):
            fields["state"] = val
        elif kl in ("signal", "sinyal"):
            fields["signal"] = val
        elif kl in ("radio type", "radyo türü"):
            fields["radio"] = val
        elif kl in ("receive rate (mbps)", "alma hızı (mbps)"):
            fields["rx"] = val
        elif kl in ("transmit rate (mbps)", "iletme hızı (mbps)"):
            fields["tx"] = val
    if fields.get("ssid") or fields.get("state"):
        extra = []
        if fields.get("radio"):
            extra.append(fields["radio"])
        if fields.get("rx") or fields.get("tx"):
            extra.append(f"↓{fields.get('rx', '?')}/↑{fields.get('tx', '?')} Mbps")
        tail = f" ({', '.join(extra)})" if extra else ""
        return f"Wi-Fi: {fields.get('state', 'Bilinmiyor')} | Ağ: {fields.get('ssid', 'Yok')} | Sinyal: {fields.get('signal', '—')}{tail}"
    code, count = _ps("@(Get-NetAdapter -Physical -ErrorAction Stop | Where-Object { $_.NdisPhysicalMedium -in 1,9 }).Count")
    if code == 0 and count == "0":
        return "Wi-Fi: Windows fiziksel kablosuz ağ bağdaştırıcısı bildirmiyor."
    return "HATA: Wi-Fi durumu okunamadı. WLAN hizmetini ve Windows konum iznini kontrol edin."


def _bt_devices_summary(detailed: bool = False) -> str:
    script = (
        "$devs = Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | Where-Object Status -eq 'OK'; "
        "foreach ($d in ($devs | Select-Object -First 12)) { "
        "  $bat = (Get-PnpDeviceProperty -InstanceId $d.InstanceId -KeyName '{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2' -ErrorAction SilentlyContinue).Data; "
        "  if ($null -ne $bat) { \"$($d.FriendlyName) (Pil %$bat)\" } else { $d.FriendlyName } "
        "}"
    )
    _, bt = _ps(script)
    devs = [line.strip() for line in bt.splitlines() if line.strip()]
    if not devs:
        return "Bluetooth: Etkin aygıt bulunamadı veya kapalı."
    if detailed:
        return "Bluetooth aygıtları:\n" + "\n".join(f"- {d}" for d in devs)
    return "Bluetooth (etkin aygıtlar): " + ", ".join(devs[:8])


def _toggle_radio(tgt: str, state: str) -> str:
    kind = "Bluetooth" if tgt == "bluetooth" else "WiFi"
    want = "On" if (state or "on").strip().lower() in ("on", "ac", "aç", "enable", "1") else "Off"
    script = (
        "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
        "$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]; "
        "function Await($op, $t) { $m = $asTask.MakeGenericMethod($t); $task = $m.Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }; "
        "[Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null; "
        "$access = Await ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus]); "
        "$radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]]); "
        f"$r = $radios | Where-Object {{ $_.Kind -eq '{kind}' }} | Select-Object -First 1; "
        "if ($null -eq $r) { 'YOK'; exit 0 }; "
        f"$res = Await ($r.SetStateAsync('{want}')) ([Windows.Devices.Radios.RadioAccessStatus]); "
        "Write-Output \"$access|$res\""
    )
    rc, out = _ps(script, timeout=15)
    if "YOK" in out:
        return f"HATA: {kind} radyo donanımı bulunamadı."
    if rc == 0 and "Allowed" in out:
        tr = "açıldı" if want == "On" else "kapatıldı"
        return f"{kind} {tr}."
    return f"HATA: {kind} durumu değiştirilemedi ({out[:200]}). Windows ayarları gerekebilir."


def run(target: str = "status", action: str = "status", ssid: str = "", state: str = "on") -> str:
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

    if act == "hotspot":
        _, out = _run_cmd(["netsh", "wlan", "show", "hostednetwork"])
        os.startfile("ms-settings:network-mobilehotspot")
        return "Windows Mobil Etkin Nokta ayarları açıldı.\n" + "\n".join(out.splitlines()[:8])

    if act == "scan":
        _, out = _run_cmd(["netsh", "wlan", "show", "networks", "mode=bssid"])
        rows = _parse_wifi_scan(out)
        if not rows:
            return out[:500] or "Wi-Fi ağı taranamadı."
        lines = [f"- {name} (%{sig}, {auth}" + (f", K{ch}" if ch else "") + ")" for sig, name, auth, ch in rows[:15]]
        return "Yakındaki Wi-Fi ağları (en güçlü ilk):\n" + "\n".join(lines)

    if act == "profiles":
        _, out = _run_cmd(["netsh", "wlan", "show", "profiles"])
        profs = [m.group(1).strip() for line in out.splitlines() for m in [re.match(r"^\s*(?:All User Profile|Tüm Kullanıcı Profili)\s*:\s*(.+)$", line, re.I)] if m]
        return "Kayıtlı Wi-Fi profilleri:\n" + "\n".join(f"- {p}" for p in profs) if profs else (out[:400] or "Kayıtlı Wi-Fi profili yok.")

    if act == "password":
        name = (ssid or "").strip()
        if not name or any(ch in name for ch in ('"', "\n", "\r", "&", "|")):
            return "HATA: Geçerli bir kayıtlı Wi-Fi adı (ssid) belirtin."
        rc, out = _run_cmd(["netsh", "wlan", "show", "profile", f"name={name}", "key=clear"])
        if rc != 0:
            return f"HATA: '{name}' profili okunamadı."
        for line in out.splitlines():
            m = re.match(r"^\s*(?:Key Content|Anahtar İçeriği)\s*:\s*(.+)$", line, re.I)
            if m:
                return f"'{name}' Wi-Fi parolası: {m.group(1).strip()}"
        return f"'{name}' profilinde kayıtlı parola bulunamadı (açık ağ veya yönetici izni gerekebilir)."

    if act == "connect":
        name = (ssid or "").strip()
        if not name or any(ch in name for ch in ('"', "\n", "\r")):
            return "HATA: Geçerli bir Wi-Fi adı (ssid) belirtin."
        rc, out = _run_cmd(["netsh", "wlan", "connect", f"name={name}"])
        return out or (f"'{name}' ağına bağlanma isteği gönderildi." if rc == 0 else f"HATA: '{name}' ağına bağlanılamadı.")

    if act == "disconnect":
        rc, out = _run_cmd(["netsh", "wlan", "disconnect"])
        return out or ("Wi-Fi bağlantısı kesildi." if rc == 0 else "HATA: Wi-Fi bağlantısı kesilemedi.")

    if act == "bt_devices":
        return _bt_devices_summary(detailed=True)

    if act == "toggle":
        if tgt not in ("wifi", "bluetooth"):
            return "HATA: toggle için target='wifi' veya 'bluetooth' olmalıdır."
        return _toggle_radio(tgt, state)

    if act == "status":
        sections: list[str] = []
        if tgt in ("status", "wifi"):
            sections.append(_wifi_status_line())
        if tgt in ("status", "bluetooth"):
            sections.append(_bt_devices_summary(detailed=False))
        return "\n".join(sections)

    return "HATA: Geçersiz action. Kullanılabilir değerler: status, scan, connect, disconnect, profiles, password, bt_devices, toggle, hotspot, open_settings."

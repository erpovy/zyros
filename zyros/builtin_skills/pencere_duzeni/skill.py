"""Açık pencereleri çoklu ekrana hizalar, üste sabitler, şeffaflık ayarlar, listeler veya çalışma alanı kaydeder."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path

import psutil
import pygetwindow

PROCESS_ALIASES = {
    "vscode": "code",
    "vs code": "code",
    "not defteri": "notepad",
    "hesap makinesi": "calculator",
    "terminal": "windowsterminal",
}


def _workspaces_path() -> Path:
    root = Path(os.environ.get("ZYROS_DATA_DIR") or Path.home() / ".zyros")
    root.mkdir(parents=True, exist_ok=True)
    return root / "workspaces.json"


def _pid_of(hwnd: int) -> int:
    try:
        pid = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0


def _proc_name(hwnd: int) -> str:
    pid = _pid_of(hwnd)
    if not pid:
        return ""
    try:
        return psutil.Process(pid).name()
    except Exception:
        return ""


class _MON_INFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def _monitors_work_areas() -> list[tuple[int, int, int, int]]:
    areas: list[tuple[int, int, int, int]] = []
    try:
        user32 = ctypes.windll.user32

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
        def cb(hmon, _hdc, _rect, _lparam):
            info = _MON_INFO()
            info.cbSize = ctypes.sizeof(_MON_INFO)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                r = info.rcWork
                areas.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
            return True

        user32.EnumDisplayMonitors(0, 0, cb, 0)
    except Exception:
        pass
    if not areas:
        rect = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            areas.append((rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top))
        else:
            areas.append((0, 0, 1920, 1040))
    return areas


def _work_area(monitor: int = 1) -> tuple[int, int, int, int]:
    areas = _monitors_work_areas()
    idx = max(0, min(int(monitor or 1) - 1, len(areas) - 1))
    return areas[idx]


def _find_win(query: str):
    q = (query or "").strip().lower()
    if not q:
        return None
    alias = PROCESS_ALIASES.get(q, q)
    for w in pygetwindow.getAllWindows():
        t = (w.title or "").strip()
        if t and "zyros" not in t.lower() and q in t.lower():
            return w
    for w in pygetwindow.getAllWindows():
        t = (w.title or "").strip()
        if not t or "zyros" in t.lower():
            continue
        pname = _proc_name(getattr(w, "_hWnd", 0)).lower()
        if pname and (alias in pname or q in pname):
            return w
    return None


def _place(win, x: int, y: int, w: int, h: int) -> None:
    try:
        if getattr(win, "isMinimized", False) or getattr(win, "isMaximized", False):
            win.restore()
    except Exception:
        pass
    try:
        win.moveTo(x, y)
        win.resizeTo(w, h)
    except Exception:
        hwnd = getattr(win, "_hWnd", None)
        if isinstance(hwnd, int) and hwnd:
            ctypes.windll.user32.MoveWindow(hwnd, x, y, w, h, True)
    try:
        win.activate()
    except Exception:
        hwnd = getattr(win, "_hWnd", None)
        if isinstance(hwnd, int) and hwnd:
            ctypes.windll.user32.BringWindowToTop(hwnd)
            ctypes.windll.user32.SetForegroundWindow(hwnd)


def _list_windows() -> str:
    rows: list[str] = []
    for w in pygetwindow.getAllWindows():
        t = (w.title or "").strip()
        if not t or "zyros" in t.lower():
            continue
        width = getattr(w, "width", 0) or 0
        height = getattr(w, "height", 0) or 0
        if width < 80 or height < 50:
            continue
        pname = _proc_name(getattr(w, "_hWnd", 0))
        state = "simge" if getattr(w, "isMinimized", False) else ("tam" if getattr(w, "isMaximized", False) else f"{width}x{height}")
        rows.append(f"- {t[:60]} [{pname or '?'}, {state}]")
    return "Açık pencereler:\n" + "\n".join(rows[:25]) if rows else "Listelenecek açık pencere yok."


def _save_workspace(name: str) -> str:
    ws_name = (name or "varsayilan").strip()
    entries: list[dict] = []
    for w in pygetwindow.getAllWindows():
        t = (w.title or "").strip()
        if not t or "zyros" in t.lower():
            continue
        width = getattr(w, "width", 0) or 0
        height = getattr(w, "height", 0) or 0
        if width < 100 or height < 80 or getattr(w, "isMinimized", False):
            continue
        entries.append({
            "title": t,
            "process": _proc_name(getattr(w, "_hWnd", 0)),
            "x": int(getattr(w, "left", 0)),
            "y": int(getattr(w, "top", 0)),
            "w": int(width),
            "h": int(height),
        })
    p = _workspaces_path()
    try:
        all_ws = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
        if not isinstance(all_ws, dict):
            all_ws = {}
    except Exception:
        all_ws = {}
    all_ws[ws_name] = entries[:20]
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(all_ws, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    return f"'{ws_name}' çalışma alanı kaydedildi ({len(entries[:20])} pencere)."


def _restore_workspace(name: str) -> str:
    ws_name = (name or "varsayilan").strip()
    p = _workspaces_path()
    if not p.is_file():
        return "HATA: Kayıtlı çalışma alanı yok."
    try:
        all_ws = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return "HATA: Çalışma alanı dosyası okunamadı."
    entries = all_ws.get(ws_name)
    if not isinstance(entries, list) or not entries:
        return f"HATA: '{ws_name}' çalışma alanı bulunamadı."
    restored = 0
    for ent in entries:
        w = _find_win(ent.get("title", "")) or _find_win(ent.get("process", ""))
        if w:
            _place(w, int(ent["x"]), int(ent["y"]), int(ent["w"]), int(ent["h"]))
            restored += 1
    return f"'{ws_name}' çalışma alanı geri yüklendi ({restored}/{len(entries)} pencere)."


def run(
    layout: str,
    title: str = "",
    second_title: str = "",
    third_title: str = "",
    fourth_title: str = "",
    monitor: int = 1,
    opacity: int = 85,
    workspace: str = "varsayilan",
) -> str:
    mode = (layout or "").strip().lower()
    if mode == "list":
        return _list_windows()
    if mode == "save_workspace":
        return _save_workspace(workspace)
    if mode == "restore_workspace":
        return _restore_workspace(workspace)

    win1 = _find_win(title)
    if not win1:
        return f"HATA: '{title}' içeren pencere bulunamadı."

    ax, ay, aw, ah = _work_area(monitor)
    half_w = aw // 2
    half_h = ah // 2

    if mode in ("sol", "left"):
        _place(win1, ax, ay, half_w, ah)
        return f"'{win1.title}' sol yarıya yerleştirildi."
    if mode in ("sag", "sağ", "right"):
        _place(win1, ax + half_w, ay, aw - half_w, ah)
        return f"'{win1.title}' sağ yarıya yerleştirildi."
    if mode == "sol_ucde_bir":
        _place(win1, ax, ay, aw // 3, ah)
        return f"'{win1.title}' sol 1/3 alana yerleştirildi."
    if mode == "sag_ucde_iki":
        w1 = aw // 3
        _place(win1, ax + w1, ay, aw - w1, ah)
        return f"'{win1.title}' sağ 2/3 alana yerleştirildi."
    if mode == "sol_ucde_iki":
        _place(win1, ax, ay, (aw * 2) // 3, ah)
        return f"'{win1.title}' sol 2/3 alana yerleştirildi."
    if mode == "sag_ucde_bir":
        w1 = (aw * 2) // 3
        _place(win1, ax + w1, ay, aw - w1, ah)
        return f"'{win1.title}' sağ 1/3 alana yerleştirildi."
    if mode in ("ortala", "center"):
        cw, ch = int(aw * 0.76), int(ah * 0.82)
        _place(win1, ax + (aw - cw) // 2, ay + (ah - ch) // 2, cw, ch)
        return f"'{win1.title}' ortaya hizalandı."
    if mode == "diger_ekran":
        areas = _monitors_work_areas()
        if len(areas) < 2:
            return "Yalnızca 1 monitör algılandı."
        cx = getattr(win1, "left", 0) + (getattr(win1, "width", 100) // 2)
        cy = getattr(win1, "top", 0) + (getattr(win1, "height", 100) // 2)
        cur_idx = 0
        for idx, (mx, my, mw, mh) in enumerate(areas):
            if mx <= cx < mx + mw and my <= cy < my + mh:
                cur_idx = idx
                break
        nxt = areas[(cur_idx + 1) % len(areas)]
        _place(win1, nxt[0] + int(nxt[2] * 0.08), nxt[1] + int(nxt[3] * 0.08), int(nxt[2] * 0.84), int(nxt[3] * 0.84))
        return f"'{win1.title}' diğer ekrana taşındı."
    if mode == "ustte_tut":
        hwnd = getattr(win1, "_hWnd", None)
        if not isinstance(hwnd, int) or not hwnd:
            return "HATA: Pencere tanıtıcısı (HWND) alınamadı."
        ex_style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
        is_top = bool(ex_style & 0x00000008)
        flag = -2 if is_top else -1  # HWND_NOTOPMOST : HWND_TOPMOST
        ctypes.windll.user32.SetWindowPos(hwnd, flag, 0, 0, 0, 0, 0x0001 | 0x0002)
        return f"'{win1.title}' her zaman üstte modu {'kapatıldı' if is_top else 'açıldı'}."
    if mode == "seffaflik":
        hwnd = getattr(win1, "_hWnd", None)
        if not isinstance(hwnd, int) or not hwnd:
            return "HATA: Pencere tanıtıcısı (HWND) alınamadı."
        pct = max(20, min(int(opacity or 85), 100))
        alpha = int(round(pct * 255 / 100))
        ex_style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
        ctypes.windll.user32.SetWindowLongW(hwnd, -20, ex_style | 0x00080000)
        ctypes.windll.user32.SetLayeredWindowAttributes(hwnd, 0, alpha, 0x00000002)
        return f"'{win1.title}' şeffaflığı %{pct} yapıldı."
    if mode in ("kucult", "küçült", "minimize"):
        try:
            win1.minimize()
        except Exception:
            hwnd = getattr(win1, "_hWnd", None)
            if isinstance(hwnd, int) and hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 6)
        return f"'{win1.title}' simge durumuna küçültüldü."
    if mode in ("kapat", "close"):
        try:
            win1.close()
        except Exception:
            hwnd = getattr(win1, "_hWnd", None)
            if isinstance(hwnd, int) and hwnd:
                ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)
        return f"'{win1.title}' kapatma isteği gönderildi."
    if mode in ("tam", "max", "maximize"):
        try:
            win1.maximize()
            win1.activate()
        except Exception:
            _place(win1, ax, ay, aw, ah)
        return f"'{win1.title}' tam ekran yapıldı."
    if mode in ("yan_yana", "split", "yanyana"):
        if not second_title or not second_title.strip():
            return "HATA: 'yan_yana' düzeni için second_title de verilmelidir."
        win2 = _find_win(second_title)
        if not win2:
            return f"HATA: '{second_title}' içeren ikinci pencere bulunamadı."
        _place(win1, ax, ay, half_w, ah)
        _place(win2, ax + half_w, ay, aw - half_w, ah)
        return f"'{win1.title}' sola, '{win2.title}' sağa hizalandı."
    if mode in ("ust_alt", "üst_alt", "vertical"):
        if not second_title or not second_title.strip():
            return "HATA: 'ust_alt' düzeni için second_title de verilmelidir."
        win2 = _find_win(second_title)
        if not win2:
            return f"HATA: '{second_title}' içeren ikinci pencere bulunamadı."
        _place(win1, ax, ay, aw, half_h)
        _place(win2, ax, ay + half_h, aw, ah - half_h)
        return f"'{win1.title}' üste, '{win2.title}' alta hizalandı."
    if mode in ("dortlu", "dörtlü", "grid"):
        queries = [q for q in (title, second_title, third_title, fourth_title) if q and q.strip()]
        slots = [
            (ax, ay, half_w, half_h),
            (ax + half_w, ay, aw - half_w, half_h),
            (ax, ay + half_h, half_w, ah - half_h),
            (ax + half_w, ay + half_h, aw - half_w, ah - half_h),
        ]
        placed: list[str] = []
        for idx, q in enumerate(queries[:4]):
            w = win1 if idx == 0 else _find_win(q)
            if w:
                _place(w, *slots[idx])
                placed.append(w.title)
        return f"Izgara düzenine yerleştirildi: {', '.join(placed)}"
    return "HATA: Geçersiz layout."

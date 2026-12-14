"""Güvenli AST bilimsel hesap makinesi, birim/sıcaklık dönüştürücü, tarih/iş günü, dünya saatleri ve finans hesabı."""
from __future__ import annotations

import ast
import datetime as dt
import math
import operator
import re

_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_FUNCS = {
    "sin": lambda x: math.sin(math.radians(x)),
    "cos": lambda x: math.cos(math.radians(x)),
    "tan": lambda x: math.tan(math.radians(x)),
    "sin_rad": math.sin,
    "cos_rad": math.cos,
    "sqrt": math.sqrt,
    "log": math.log,
    "log10": math.log10,
    "log2": math.log2,
    "exp": math.exp,
    "abs": abs,
    "round": round,
    "floor": math.floor,
    "ceil": math.ceil,
    "pow": pow,
    "factorial": math.factorial,
    "min": min,
    "max": max,
}
_CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau}

# (kategori, temel_birime_katsayi)
_UNITS: dict[str, tuple[str, float]] = {
    # Uzunluk -> metre
    "mm": ("len", 0.001), "cm": ("len", 0.01), "m": ("len", 1.0), "km": ("len", 1000.0),
    "inch": ("len", 0.0254), "in": ("len", 0.0254), "inc": ("len", 0.0254),
    "ft": ("len", 0.3048), "foot": ("len", 0.3048), "yd": ("len", 0.9144),
    "mi": ("len", 1609.344), "mil": ("len", 1609.344), "nm": ("len", 1852.0),
    # Kütle -> gram
    "mg": ("mass", 0.001), "g": ("mass", 1.0), "gr": ("mass", 1.0), "kg": ("mass", 1000.0),
    "ton": ("mass", 1_000_000.0), "t": ("mass", 1_000_000.0),
    "oz": ("mass", 28.349523125), "ons": ("mass", 28.349523125),
    "lb": ("mass", 453.59237), "lbs": ("mass", 453.59237), "libre": ("mass", 453.59237),
    # Alan -> m2
    "m2": ("area", 1.0), "cm2": ("area", 0.0001), "km2": ("area", 1_000_000.0),
    "donum": ("area", 1000.0), "dönüm": ("area", 1000.0), "dekar": ("area", 1000.0),
    "hektar": ("area", 10_000.0), "ha": ("area", 10_000.0),
    "sqft": ("area", 0.09290304), "acre": ("area", 4046.8564224),
    # Hacim -> litre
    "ml": ("vol", 0.001), "l": ("vol", 1.0), "lt": ("vol", 1.0), "litre": ("vol", 1.0),
    "m3": ("vol", 1000.0), "gal": ("vol", 3.785411784), "galon": ("vol", 3.785411784),
    # Hız -> m/s
    "ms": ("spd", 1.0), "m/s": ("spd", 1.0), "kmh": ("spd", 1 / 3.6), "km/s": ("spd", 1 / 3.6), "km/h": ("spd", 1 / 3.6),
    "mph": ("spd", 0.44704), "knot": ("spd", 0.514444),
    # Veri -> byte
    "b": ("data", 1.0), "byte": ("data", 1.0),
    "kb": ("data", 1000.0), "mb": ("data", 1000.0 ** 2), "gb": ("data", 1000.0 ** 3), "tb": ("data", 1000.0 ** 4),
    "kib": ("data", 1024.0), "mib": ("data", 1024.0 ** 2), "gib": ("data", 1024.0 ** 3), "tib": ("data", 1024.0 ** 4),
    "bit": ("data", 0.125), "mbps_data": ("data", 125000.0),
    # Zaman -> saniye
    "sn": ("time", 1.0), "s": ("time", 1.0), "dk": ("time", 60.0), "min": ("time", 60.0),
    "sa": ("time", 3600.0), "saat": ("time", 3600.0), "hr": ("time", 3600.0),
    "gun": ("time", 86400.0), "gün": ("time", 86400.0), "hafta": ("time", 604800.0),
    # Basınç -> Pa
    "pa": ("pres", 1.0), "kpa": ("pres", 1000.0), "bar": ("pres", 100_000.0), "atm": ("pres", 101325.0), "psi": ("pres", 6894.757),
    # Enerji -> Joule
    "j": ("eng", 1.0), "kj": ("eng", 1000.0), "cal": ("eng", 4.184), "kcal": ("eng", 4184.0), "kwh": ("eng", 3_600_000.0),
}
_TEMP_ALIASES = {"c": "c", "celsius": "c", "santigrat": "c", "f": "f", "fahrenheit": "f", "k": "k", "kelvin": "k"}

_CITY_TZ: dict[str, tuple[str, float]] = {
    "istanbul": ("İstanbul", 3.0), "ankara": ("Ankara", 3.0), "izmir": ("İzmir", 3.0),
    "utc": ("UTC", 0.0), "gmt": ("GMT", 0.0),
    "londra": ("Londra", 0.0), "london": ("Londra", 0.0),
    "berlin": ("Berlin", 1.0), "paris": ("Paris", 1.0), "roma": ("Roma", 1.0), "madrid": ("Madrid", 1.0), "amsterdam": ("Amsterdam", 1.0),
    "atina": ("Atina", 2.0), "kahire": ("Kahire", 2.0),
    "moskova": ("Moskova", 3.0), "riyad": ("Riyad", 3.0), "dubai": ("Dubai", 4.0), "baku": ("Bakü", 4.0), "bakü": ("Bakü", 4.0),
    "delhi": ("Yeni Delhi", 5.5), "bangkok": ("Bangkok", 7.0), "singapur": ("Singapur", 8.0), "pekin": ("Pekin", 8.0),
    "tokyo": ("Tokyo", 9.0), "seul": ("Seul", 9.0), "sidney": ("Sidney", 11.0), "sydney": ("Sidney", 11.0),
    "new york": ("New York", -5.0), "miami": ("Miami", -5.0), "toronto": ("Toronto", -5.0),
    "chicago": ("Chicago", -6.0), "los angeles": ("Los Angeles", -8.0), "san francisco": ("San Francisco", -8.0),
}
_TR_WEEKDAYS = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar")


def _eval_ast(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_ast(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.Name):
        if node.id in _CONSTS:
            return _CONSTS[node.id]
        raise ValueError(f"Tanımsız sembol: {node.id}")
    if isinstance(node, ast.UnaryOp):
        v = _eval_ast(node.operand)
        if isinstance(node.op, ast.USub):
            return -v
        if isinstance(node.op, ast.UAdd):
            return v
        raise ValueError("Desteklenmeyen tekli operatör")
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left = _eval_ast(node.left)
        right = _eval_ast(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("Üs değeri çok büyük")
        return float(_OPS[type(node.op)](left, right))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS:
        args = [_eval_ast(a) for a in node.args]
        return float(_FUNCS[node.func.id](*args))
    raise ValueError("Desteklenmeyen ifade")


def _calc(expr: str) -> str:
    clean = (expr or "").strip().replace(",", ".").replace("^", "**")
    clean = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)", clean)
    if not clean:
        return "HATA: İfade boş olamaz."
    try:
        tree = ast.parse(clean, mode="eval")
        res = _eval_ast(tree)
        if res.is_integer() and abs(res) < 1e15:
            return f"{expr} = {int(res):,}"
        return f"{expr} = {res:,.6f}".rstrip("0").rstrip(".")
    except Exception as exc:
        return f"HATA: Hesaplanamadı ({exc})."


def _convert_unit(val: float, from_u: str, to_u: str) -> str:
    fu = (from_u or "").strip().lower()
    tu = (to_u or "").strip().lower()
    if fu in _TEMP_ALIASES and tu in _TEMP_ALIASES:
        f_t, t_t = _TEMP_ALIASES[fu], _TEMP_ALIASES[tu]
        c_val = val if f_t == "c" else ((val - 32) * 5 / 9 if f_t == "f" else val - 273.15)
        out = c_val if t_t == "c" else (c_val * 9 / 5 + 32 if t_t == "f" else c_val + 273.15)
        return f"{val:g} {from_u} = {out:.2f} {to_u}"
    if fu not in _UNITS or tu not in _UNITS:
        return f"HATA: Desteklenmeyen birim ('{from_u}' -> '{to_u}')."
    cat1, k1 = _UNITS[fu]
    cat2, k2 = _UNITS[tu]
    if cat1 != cat2:
        return f"HATA: Farklı kategoriler çevrilemez ({from_u} vs {to_u})."
    out = val * (k1 / k2)
    return f"{val:g} {from_u} = {out:,.6f}".rstrip("0").rstrip(".") + f" {to_u}"


def _parse_d(raw: str) -> dt.date:
    s = (raw or "").strip().lower()
    today = dt.date.today()
    if not s or s in ("bugün", "bugun", "today"):
        return today
    if s in ("yarın", "yarin"):
        return today + dt.timedelta(days=1)
    if s in ("dün", "dun"):
        return today - dt.timedelta(days=1)
    return dt.date.fromisoformat(s)


def _date_calc(date1: str, date2: str, days: int) -> str:
    try:
        d1 = _parse_d(date1)
    except ValueError:
        return "HATA: Tarih YYYY-MM-DD biçiminde olmalıdır."
    if date2 and date2.strip():
        try:
            d2 = _parse_d(date2)
        except ValueError:
            return "HATA: İkinci tarih YYYY-MM-DD biçiminde olmalıdır."
        diff = (d2 - d1).days
        step = 1 if d2 >= d1 else -1
        workdays = sum(1 for i in range(abs(diff)) if (d1 + dt.timedelta(days=i * step)).weekday() < 5)
        return f"{d1.isoformat()} -> {d2.isoformat()}: {diff} gün ({abs(diff)/7:.1f} hafta, {workdays} iş günü)"
    if days:
        target = d1 + dt.timedelta(days=int(days))
        return f"{d1.isoformat()} + ({days:+d} gün) = {target.isoformat()} ({_TR_WEEKDAYS[target.weekday()]})"
    return f"{d1.isoformat()}: {_TR_WEEKDAYS[d1.weekday()]}"


def _timezone(city: str, time_str: str) -> str:
    q = (city or "").strip().lower()
    if not q:
        return "HATA: Şehir adı belirtilmelidir."
    if "->" in q:
        c1, _, c2 = q.partition("->")
        c1, c2 = c1.strip(), c2.strip()
        if c1 not in _CITY_TZ or c2 not in _CITY_TZ:
            return f"HATA: Şehir bulunamadı ({c1} veya {c2})."
        n1, off1 = _CITY_TZ[c1]
        n2, off2 = _CITY_TZ[c2]
        now_utc = dt.datetime.now(dt.timezone.utc)
        if time_str and re.match(r"^\d{1,2}:\d{2}$", time_str.strip()):
            hh, mm = map(int, time_str.strip().split(":"))
            src_dt = now_utc.replace(hour=hh, minute=mm, second=0, microsecond=0)
            dst_dt = src_dt + dt.timedelta(hours=(off2 - off1))
            return f"{n1} {hh:02d}:{mm:02d} -> {n2} {dst_dt:%H:%M}"
        diff = off2 - off1
        return f"{n1} ile {n2} arası saat farkı: {diff:+g} saat"
    if q not in _CITY_TZ:
        return f"HATA: '{city}' saat dilimi listesinde yok."
    name, off = _CITY_TZ[q]
    now_local = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=off)
    return f"{name} (UTC{off:+g}): {now_local:%d.%m.%Y %H:%M}"


def _finance(value: float, rate: float, months: int, mode: str) -> str:
    m = (mode or "kdv_ekle").strip().lower()
    val = float(value or 0)
    r = float(rate or 0)
    n = max(1, int(months or 12))
    if val <= 0:
        return "HATA: Tutar (value) sıfırdan büyük olmalıdır."
    if m == "kdv_ekle":
        kdv = val * (r / 100.0)
        return f"Matrah: {val:,.2f} | KDV (%{r:g}): {kdv:,.2f} | Toplam: {val + kdv:,.2f}"
    if m == "kdv_cikar":
        net = val / (1.0 + r / 100.0)
        return f"Toplam: {val:,.2f} | KDV Hariç: {net:,.2f} | KDV (%{r:g}): {val - net:,.2f}"
    if m == "yuzde":
        delta = val * (r / 100.0)
        return f"{val:,.2f} için %{r:+g}: fark {delta:+,.2f} -> Sonuç: {val + delta:,.2f}"
    if m == "bilesik":
        rm = r / 100.0
        total = val * ((1.0 + rm) ** n)
        return f"Ana para {val:,.2f}, {n} dönem %{r:g}: Toplam {total:,.2f} (Getiri {total - val:,.2f})"
    if m == "taksit":
        rm = r / 100.0
        if rm == 0:
            pmt = val / n
        else:
            pmt = val * (rm * (1 + rm) ** n) / (((1 + rm) ** n) - 1)
        total = pmt * n
        return f"Kredi {val:,.2f} ({n} ay, aylık %{r:g}): Aylık taksit {pmt:,.2f} | Toplam geri ödeme {total:,.2f}"
    return "HATA: Geçersiz mode."


def run(
    action: str = "calc",
    expression: str = "",
    value: float = 0,
    from_unit: str = "",
    to_unit: str = "",
    date1: str = "",
    date2: str = "",
    days: int = 0,
    city: str = "",
    time_str: str = "",
    rate: float = 20,
    months: int = 12,
    mode: str = "kdv_ekle",
) -> str:
    act = (action or "calc").strip().lower()
    if act == "calc":
        return _calc(expression)
    if act == "unit":
        return _convert_unit(float(value or 0), from_unit, to_unit)
    if act == "date":
        return _date_calc(date1, date2, days)
    if act == "timezone":
        return _timezone(city, time_str)
    if act == "finance":
        return _finance(value, rate, months, mode)
    return "HATA: Geçersiz action. Değerler: calc, unit, date, timezone, finance."

"""JSON/CSV/TSV/YAML/Markdown veri dönüştürücü, tablo sorgu, hash/JWT/Base64/parola/UUID, diff ve regex."""
from __future__ import annotations

import base64
import csv
import datetime as dt
import difflib
import hashlib
import html as html_lib
import io
import json
import os
from pathlib import Path
import re
import secrets
import string
from urllib.parse import quote, unquote
import uuid


def _resolve(raw: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser((raw or "").strip())))


def _read_input(text: str, path: str) -> tuple[str, str]:
    if path and path.strip():
        p = _resolve(path)
        if not p.is_file():
            raise FileNotFoundError(f"Dosya bulunamadı: {p}")
        return p.read_text(encoding="utf-8", errors="replace"), p.suffix.lower().lstrip(".")
    return text or "", ""


def _parse_table(raw: str, fmt: str) -> list[dict]:
    f = fmt.lower()
    if f in ("", "auto"):
        s = raw.lstrip()
        if s.startswith(("{", "[")):
            f = "json"
        elif "\t" in s.splitlines()[0]:
            f = "tsv"
        elif "," in s.splitlines()[0]:
            f = "csv"
        else:
            f = "yaml"
    if f == "json":
        obj = json.loads(raw)
        if isinstance(obj, list):
            return [r if isinstance(r, dict) else {"value": r} for r in obj]
        if isinstance(obj, dict):
            return [obj]
        raise ValueError("JSON liste veya nesne olmalıdır.")
    if f in ("csv", "tsv"):
        delim = "\t" if f == "tsv" else ","
        reader = csv.DictReader(io.StringIO(raw), delimiter=delim)
        return [dict(row) for row in reader]
    if f in ("yaml", "yml"):
        import yaml  # opsiyonel
        obj = yaml.safe_load(raw)
        if isinstance(obj, list):
            return [r if isinstance(r, dict) else {"value": r} for r in obj]
        if isinstance(obj, dict):
            return [obj]
        raise ValueError("YAML liste veya nesne olmalıdır.")
    raise ValueError(f"Desteklenmeyen kaynak biçim: {fmt}")


def _dump_table(rows: list[dict], to_fmt: str) -> str:
    tf = (to_fmt or "json").strip().lower()
    if tf == "json":
        return json.dumps(rows, ensure_ascii=False, indent=2)
    cols: list[str] = list(dict.fromkeys(k for r in rows for k in r.keys()))
    if tf in ("csv", "tsv"):
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=cols, delimiter="\t" if tf == "tsv" else ",", lineterminator="\n")
        writer.writeheader()
        for r in rows:
            writer.writerow({c: r.get(c, "") for c in cols})
        return buf.getvalue().strip()
    if tf == "markdown":
        if not cols:
            return "(Boş tablo)"
        hdr = "| " + " | ".join(cols) + " |"
        sep = "| " + " | ".join("---" for _ in cols) + " |"
        body = ["| " + " | ".join(str(r.get(c, "")).replace("|", "\\|") for c in cols) + " |" for r in rows[:100]]
        return "\n".join([hdr, sep, *body])
    if tf in ("yaml", "yml"):
        import yaml
        return yaml.safe_dump(rows, allow_unicode=True, sort_keys=False)
    raise ValueError(f"Desteklenmeyen hedef biçim: {to_fmt}")


def _maybe_write(output_path: str, content: str) -> str:
    if output_path and output_path.strip():
        out_p = _resolve(output_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(content, encoding="utf-8")
        return f"Dosyaya yazıldı ({len(content)} karakter): {out_p}"
    return content[:10000]


def _b64url_decode(seg: str) -> str:
    pad = "=" * (-len(seg) % 4)
    return base64.urlsafe_b64decode((seg + pad).encode("ascii")).decode("utf-8", errors="replace")


def run(
    action: str,
    text: str = "",
    path: str = "",
    path2: str = "",
    output_path: str = "",
    from_fmt: str = "auto",
    to_fmt: str = "json",
    algo: str = "sha256",
    pattern: str = "",
    filter_col: str = "",
    filter_val: str = "",
    agg_col: str = "",
    length: int = 16,
) -> str:
    act = (action or "").strip().lower()

    if act == "generate":
        kind = (algo or "password").strip().lower()
        n = max(6, min(int(length or 16), 128))
        if kind == "uuid":
            return str(uuid.uuid4())
        if kind == "token":
            return secrets.token_urlsafe(n)[:n]
        if kind == "hex":
            return secrets.token_hex(max(1, n // 2))
        if kind == "epoch":
            raw = (text or "").strip()
            if not raw:
                now = dt.datetime.now()
                return f"Unix epoch: {int(now.timestamp())} | Tarih: {now:%d.%m.%Y %H:%M:%S}"
            if raw.lstrip("-").isdigit():
                ts = int(raw)
                if abs(ts) > 10_000_000_000:
                    ts = ts // 1000
                d = dt.datetime.fromtimestamp(ts)
                return f"Epoch {raw} -> {d:%d.%m.%Y %H:%M:%S} (ISO: {d.isoformat()})"
            d = dt.datetime.fromisoformat(raw)
            return f"{raw} -> Unix epoch: {int(d.timestamp())}"
        alphabet = string.ascii_letters + string.digits + "!@#$%^&*-_"
        return "".join(secrets.choice(alphabet) for _ in range(n))

    if act == "diff":
        try:
            a_txt, _ = _read_input(text, path)
            b_txt, _ = _read_input(path2 if not Path(path2).exists() else "", path2 if Path(path2).exists() else "")
        except FileNotFoundError as exc:
            return f"HATA: {exc}"
        if not a_txt and not b_txt:
            return "HATA: Karşılaştırılacak iki metin veya dosya verilmelidir."
        diff_lines = list(difflib.unified_diff(
            a_txt.splitlines(), b_txt.splitlines(),
            fromfile=path or "metin1", tofile=path2 or "metin2", lineterm="",
        ))
        return "\n".join(diff_lines[:200]) if diff_lines else "İki girdi birebir aynı (fark yok)."

    try:
        raw, detected_ext = _read_input(text, path)
    except FileNotFoundError as exc:
        return f"HATA: {exc}"

    if not raw.strip() and act not in ("generate",):
        return "HATA: Girdi metni veya dosya boş."

    if act == "convert":
        src_fmt = detected_ext if (from_fmt == "auto" and detected_ext in ("json", "csv", "tsv", "yaml", "yml")) else from_fmt
        try:
            rows = _parse_table(raw, src_fmt)
            out = _dump_table(rows, to_fmt)
            return _maybe_write(output_path, out)
        except Exception as exc:
            return f"HATA: Dönüştürme hatası: {exc}"

    if act == "query":
        src_fmt = detected_ext if (from_fmt == "auto" and detected_ext in ("json", "csv", "tsv", "yaml", "yml")) else from_fmt
        try:
            rows = _parse_table(raw, src_fmt)
        except Exception as exc:
            return f"HATA: Tablo okunamadı: {exc}"
        if filter_col:
            fv = (filter_val or "").strip().lower()
            rows = [r for r in rows if fv in str(r.get(filter_col, "")).lower()]
        lines = [f"Eşleşen satır: {len(rows)}"]
        if agg_col:
            nums: list[float] = []
            for r in rows:
                v = str(r.get(agg_col, "")).replace(",", ".").strip()
                try:
                    nums.append(float(v))
                except ValueError:
                    continue
            if nums:
                lines.append(
                    f"Sütun '{agg_col}': toplam={sum(nums):,.2f} | ort={sum(nums)/len(nums):,.2f} | min={min(nums):g} | max={max(nums):g}"
                )
        if rows:
            lines.append(_dump_table(rows[:20], to_fmt or "markdown"))
        return "\n".join(lines)

    if act == "format":
        try:
            obj = json.loads(raw)
            return _maybe_write(output_path, json.dumps(obj, ensure_ascii=False, indent=2))
        except Exception as exc:
            return f"HATA: Geçerli JSON değil: {exc}"

    if act == "hash":
        alg = (algo or "sha256").strip().lower()
        if alg not in ("md5", "sha1", "sha256", "sha512"):
            return "HATA: Geçersiz hash algoritması (md5, sha1, sha256, sha512)."
        h = hashlib.new(alg)
        if path and path.strip():
            with _resolve(path).open("rb") as fh:
                while blk := fh.read(65536):
                    h.update(blk)
        else:
            h.update(raw.encode("utf-8"))
        digest = h.hexdigest()
        if pattern and pattern.strip():
            ok = digest.lower() == pattern.strip().lower()
            return f"{alg.upper()}: {digest}\nDoğrulama: {'EŞLEŞTİ' if ok else 'EŞLEŞMEDİ'}"
        return f"{alg.upper()}: {digest}"

    if act in ("encode", "decode"):
        alg = (algo or "base64").strip().lower()
        try:
            if alg == "base64":
                out = base64.b64encode(raw.encode("utf-8")).decode("ascii") if act == "encode" else base64.b64decode(raw.encode("ascii")).decode("utf-8", errors="replace")
            elif alg == "url":
                out = quote(raw, safe="") if act == "encode" else unquote(raw)
            elif alg == "hex":
                out = raw.encode("utf-8").hex() if act == "encode" else bytes.fromhex(raw.strip()).decode("utf-8", errors="replace")
            elif alg == "html":
                out = html_lib.escape(raw) if act == "encode" else html_lib.unescape(raw)
            else:
                return "HATA: encode/decode için algo 'base64', 'url', 'hex' veya 'html' olmalıdır."
            return _maybe_write(output_path, out)
        except Exception as exc:
            return f"HATA: {act} işlemi başarısız: {exc}"

    if act == "jwt":
        parts = raw.strip().split(".")
        if len(parts) < 2:
            return "HATA: Geçerli JWT biçimi değil (en az header.payload beklenir)."
        try:
            hdr = json.loads(_b64url_decode(parts[0]))
            pay = json.loads(_b64url_decode(parts[1]))
            lines = [
                "JWT Header: " + json.dumps(hdr, ensure_ascii=False),
                "JWT Payload: " + json.dumps(pay, ensure_ascii=False, indent=2),
            ]
            for ts_key, lbl in (("iat", "Veriliş"), ("exp", "Bitiş")):
                if isinstance(pay.get(ts_key), (int, float)):
                    d = dt.datetime.fromtimestamp(float(pay[ts_key]))
                    lines.append(f"{lbl} ({ts_key}): {d:%d.%m.%Y %H:%M:%S}")
            return "\n".join(lines)
        except Exception as exc:
            return f"HATA: JWT çözümlenemedi: {exc}"

    if act == "regex":
        if not pattern:
            return "HATA: regex deseni (pattern) belirtilmelidir."
        try:
            rx = re.compile(pattern, re.M)
        except re.error as exc:
            return f"HATA: Geçersiz regex: {exc}"
        matches = list(rx.finditer(raw))
        if not matches:
            return "Eşleşme bulunamadı."
        lines = [f"{len(matches)} eşleşme bulundu:"]
        for i, m in enumerate(matches[:25], 1):
            grp = f" | gruplar={m.groups()}" if m.groups() else ""
            lines.append(f"{i}. '{m.group(0)}' (konum {m.start()}-{m.end()}){grp}")
        return "\n".join(lines)

    return "HATA: Geçersiz action."

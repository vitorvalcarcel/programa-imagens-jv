import base64
import csv
import importlib.util
import io
import json
import mimetypes
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import unicodedata
import webbrowser
from collections import OrderedDict
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


def ensure_dependencies():
    missing = []
    if importlib.util.find_spec("PIL") is None:
        missing.append("pillow")
    if importlib.util.find_spec("pillow_heif") is None:
        missing.append("pillow-heif")
    if missing:
        print(f"Instalando bibliotecas necessárias ({', '.join(missing)})...", flush=True)
        subprocess.check_call([sys.executable, "-m", "pip", "install", *missing])


ensure_dependencies()

from PIL import Image, ImageOps
import pillow_heif

pillow_heif.register_heif_opener()

APP_DIR = Path(__file__).resolve().parent
BASE_DIR = APP_DIR.parent
FOTOS_DIR = BASE_DIR / "Fotos"
CSV_PATH = BASE_DIR / "PIBIC - Lagartas(Dados_Ajustados).csv"
BACKUP_DIR = APP_DIR / "backups"
CONFIG_PATH = APP_DIR / "config.json"
INDEX_PATH = APP_DIR / "index.html"

CSV_HEADERS = [
    "Data",
    "Local",
    "Responsável",
    "Indivíduo",
    "Artrópode",
    "Ave",
    "Mamífero",
    "Réptil",
    "Obs",
    "Arquivos",
]

IMAGE_EXTS = {".heic", ".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXTS = {".mov", ".mp4"}

LOCAL_MAP = [
    (re.compile(r"je[qg]uitib[aá]s?", re.I), "Jequitibas"),
    (re.compile(r"[aá]guas?\s*claras?", re.I), "Águas Claras"),
    (re.compile(r"cortado", re.I), "Cortado"),
    (re.compile(r"fal\s*1", re.I), "FAL1"),
    (re.compile(r"fal\s*2", re.I), "FAL2"),
    (re.compile(r"(saburo\s*)?onoyama", re.I), "Saburo Onoyama"),
    (re.compile(r"pnb\s*1", re.I), "PNB1"),
    (re.compile(r"pnb\s*2", re.I), "PNB2"),
    (re.compile(r"ibge", re.I), "IBGE"),
    (re.compile(r"jbb", re.I), "JBB"),
]

CANONICAL_LOCAIS = [
    "Águas Claras",
    "Cortado",
    "FAL1",
    "FAL2",
    "IBGE",
    "JBB",
    "Jequitibas",
    "PNB1",
    "PNB2",
    "Saburo Onoyama",
]


class LRUCache:
    def __init__(self, capacity: int):
        self.capacity = capacity
        self.cache = OrderedDict()
        self.lock = threading.Lock()

    def get(self, key):
        with self.lock:
            if key not in self.cache:
                return None
            self.cache.move_to_end(key)
            return self.cache[key]

    def put(self, key, value):
        with self.lock:
            if key in self.cache:
                self.cache.move_to_end(key)
            self.cache[key] = value
            while len(self.cache) > self.capacity:
                self.cache.popitem(last=False)


THUMB_CACHE = LRUCache(500)
FULL_CACHE = LRUCache(32)
DECODE_LOCKS = {}
DECODE_LOCKS_GUARD = threading.Lock()
CSV_LOCK = threading.Lock()


def get_decode_lock(key):
    with DECODE_LOCKS_GUARD:
        lock = DECODE_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            DECODE_LOCKS[key] = lock
        return lock


def natural_sort_key(name: str):
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", name)]


def parse_folder_metadata(folder_name: str):
    raw = folder_name.strip()
    date_str = ""
    rest = raw

    m = re.match(r"^(\d{1,2}(?:-\d{1,2})?)[_-](\d{1,2})[_-](\d{4})\s*(.*)$", raw)
    if m:
        day_part, month_part, year_part, rest = m.groups()
        if "-" in day_part:
            d1, d2 = day_part.split("-", 1)
            date_str = f"{d1.zfill(2)}-{d2.zfill(2)}/{month_part.zfill(2)}/{year_part}"
        else:
            date_str = f"{day_part.zfill(2)}/{month_part.zfill(2)}/{year_part}"
    else:
        m2 = re.match(r"^(\d{4})[_-](\d{1,2})[_-](\d{1,2})\s*(.*)$", raw)
        if m2:
            year_part, month_part, day_part, rest = m2.groups()
            date_str = f"{day_part.zfill(2)}/{month_part.zfill(2)}/{year_part}"

    local_str = ""
    for pattern, canonical in LOCAL_MAP:
        if pattern.search(rest):
            local_str = canonical
            break

    if not local_str:
        cleaned = re.sub(r"\bOK\b", "", rest, flags=re.I)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_")
        local_str = cleaned

    return date_str, local_str


def folder_sort_key(folder_name: str):
    date_str, local_str = parse_folder_metadata(folder_name)
    m = re.match(r"^(\d{2})(?:-\d{2})?/(\d{2})/(\d{4})$", date_str)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return (0, y, mo, d, local_str.lower(), folder_name.lower())
    return (1, 0, 0, 0, local_str.lower(), folder_name.lower())


def ensure_csv_exists():
    if not CSV_PATH.exists():
        with CSV_PATH.open("w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f, delimiter=";").writerow(CSV_HEADERS)


def strip_accents(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFD", text) if unicodedata.category(ch) != "Mn"
    ).lower().strip()


def decode_csv_text(raw_bytes: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin1"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("latin1", errors="replace")


def append_obs(obs: str, note: str) -> str:
    note = note.strip()
    if not note:
        return obs
    return f"{obs} | {note}" if obs else note


def parse_imported_csv(raw_bytes: bytes):
    text = decode_csv_text(raw_bytes)
    first_line = text.splitlines()[0] if text.splitlines() else ""
    delimiter = ";" if first_line.count(";") >= first_line.count(",") else ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    if not rows:
        raise ValueError("Arquivo CSV vazio.")

    headers_norm = [strip_accents(h) for h in rows[0]]

    def find_col(*names):
        for n in names:
            if n in headers_norm:
                return headers_norm.index(n)
        return None

    is_adjusted = (
        find_col("individuo", "etiqueta") is not None
        and find_col("artropode") is not None
        and find_col("ave") is not None
        and find_col("mamifero") is not None
        and find_col("reptil") is not None
    )

    if is_adjusted:
        c_dat = find_col("data")
        c_loc = find_col("local")
        c_res = find_col("responsavel")
        c_ind = find_col("individuo", "etiqueta")
        c_art = find_col("artropode")
        c_ave = find_col("ave")
        c_mam = find_col("mamifero")
        c_rep = find_col("reptil")
        c_obs = find_col("obs", "observacao")
        c_arq = find_col("arquivos", "arquivo")

        def cell(row, idx):
            return row[idx].strip() if idx is not None and idx < len(row) else ""

        records = []
        for row in rows[1:]:
            if not any(c.strip() for c in row):
                continue
            records.append(
                {
                    "data": cell(row, c_dat),
                    "local": cell(row, c_loc),
                    "responsavel": cell(row, c_res),
                    "etiqueta": cell(row, c_ind),
                    "artropode": cell(row, c_art),
                    "ave": cell(row, c_ave),
                    "mamifero": cell(row, c_mam),
                    "reptil": cell(row, c_rep),
                    "observacao": cell(row, c_obs),
                    "arquivos": cell(row, c_arq),
                }
            )
        return records, "ajustado"

    c_dat = find_col("data")
    c_loc = find_col("local")
    c_res = find_col("responsavel")
    c_ind = find_col("individuo", "etiqueta")
    c_tipo = find_col("tipo de predacao", "tipo")
    c_quant = find_col("quantidade", "qtd")
    c_obs = find_col("obs", "observacao")

    if c_tipo is None or c_ind is None:
        raise ValueError(
            "Colunas não reconhecidas. O CSV precisa ter 'Indivíduo'/'Etiqueta' e 'Tipo de predação' (ou já estar no formato ajustado)."
        )

    def cell(row, idx):
        return row[idx].strip() if idx is not None and idx < len(row) else ""

    cat_patterns = [
        ("artropode", re.compile(r"artr[oó]pod", re.I)),
        ("ave", re.compile(r"\baves?\b", re.I)),
        ("mamifero", re.compile(r"mam[ií]fer", re.I)),
        ("reptil", re.compile(r"r[eé]pt", re.I)),
    ]

    records = []
    for row in rows[1:]:
        if not any(c.strip() for c in row):
            continue
        data = cell(row, c_dat)
        local = cell(row, c_loc)
        responsavel = cell(row, c_res)
        etiqueta = cell(row, c_ind)
        tipo = cell(row, c_tipo)
        quant = cell(row, c_quant)
        obs = cell(row, c_obs)

        tipo_norm = strip_accents(tipo)
        counts = {"artropode": "", "ave": "", "mamifero": "", "reptil": ""}

        if tipo_norm == "" and quant == "":
            pass
        elif tipo_norm == "sem marca":
            counts = {"artropode": "0", "ave": "0", "mamifero": "0", "reptil": "0"}
            if quant:
                obs = append_obs(obs, quant)
        elif "nao reposta" in tipo_norm:
            counts = {"artropode": "0", "ave": "0", "mamifero": "0", "reptil": "0"}
            obs = append_obs(obs, "Não Reposta")
        else:
            matched_cats = [k for k, pat in cat_patterns if pat.search(tipo)]
            if not matched_cats:
                counts = {"artropode": "0", "ave": "0", "mamifero": "0", "reptil": "0"}
                obs = append_obs(obs, f"{tipo} ({quant})" if quant else tipo)
            elif len(matched_cats) == 1:
                cat = matched_cats[0]
                nums = {k: 0 for k in counts}
                if quant.isdigit():
                    nums[cat] = int(quant)
                elif quant == "10+":
                    nums[cat] = 10
                    obs = append_obs(obs, "Quantidade original: 10+")
                elif quant == "":
                    nums[cat] = 1
                    obs = append_obs(obs, "Qtd não informada na planilha original")
                else:
                    nums[cat] = 1
                    obs = append_obs(obs, quant)
                counts = {k: str(v) for k, v in nums.items()}
            else:
                nums = {k: 0 for k in counts}
                for cat, pat in cat_patterns:
                    if cat not in matched_cats:
                        continue
                    m_qty = re.search(pat.pattern + r"[^:;\d]*[:\-]?\s*(\d+)", quant, re.I)
                    if m_qty:
                        nums[cat] = int(m_qty.group(1))
                    else:
                        nums[cat] = 1
                if "pata" in tipo_norm and "pata" in strip_accents(quant):
                    m_pata = re.search(r"(\d+)\s*marcas?\s*de\s*pata", quant, re.I)
                    if m_pata:
                        nums["mamifero"] = int(m_pata.group(1))
                    obs = append_obs(obs, f"Pata de Mamífero ({m_pata.group(0)})" if m_pata else quant)
                counts = {k: str(v) for k, v in nums.items()}

        records.append(
            {
                "data": data,
                "local": local,
                "responsavel": responsavel,
                "etiqueta": etiqueta,
                "artropode": counts["artropode"],
                "ave": counts["ave"],
                "mamifero": counts["mamifero"],
                "reptil": counts["reptil"],
                "observacao": obs,
                "arquivos": "",
            }
        )
    return records, "legado"


def auto_bootstrap_workspace():
    FOTOS_DIR.mkdir(parents=True, exist_ok=True)
    if CSV_PATH.exists():
        return
    candidates = []
    default_legacy = BASE_DIR / "PIBIC - Lagartas(Dados).csv"
    if default_legacy.is_file():
        candidates.append(default_legacy)
    for p in sorted(BASE_DIR.glob("*.csv")):
        if p == CSV_PATH or p == default_legacy:
            continue
        if "resultados parciais" in p.name.lower():
            continue
        candidates.append(p)
    for cand in candidates:
        try:
            records, fmt = parse_imported_csv(cand.read_bytes())
            write_records(records)
            print(
                f"Base importada automaticamente de '{cand.name}' ({len(records)} registros, formato {fmt}).",
                flush=True,
            )
            return
        except Exception:
            continue
    ensure_csv_exists()


def backup_csv_once():
    if not CSV_PATH.exists():
        return
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = BACKUP_DIR / f"backup_{stamp}.csv"
    shutil.copy2(CSV_PATH, dst)
    backups = sorted(BACKUP_DIR.glob("backup_*.csv"))
    for old in backups[:-15]:
        old.unlink(missing_ok=True)


def read_records():
    ensure_csv_exists()
    with CSV_LOCK:
        with CSV_PATH.open("r", encoding="utf-8-sig", newline="") as f:
            reader = list(csv.reader(f, delimiter=";"))
    if not reader:
        return []
    records = []
    for idx, row in enumerate(reader[1:], start=1):
        padded = [(c or "").strip() for c in (row + [""] * len(CSV_HEADERS))[: len(CSV_HEADERS)]]
        records.append(
            {
                "id": idx,
                "data": padded[0],
                "local": padded[1],
                "responsavel": padded[2],
                "etiqueta": padded[3],
                "artropode": padded[4],
                "ave": padded[5],
                "mamifero": padded[6],
                "reptil": padded[7],
                "observacao": padded[8],
                "arquivos": padded[9],
            }
        )
    return records


def write_records(records):
    with CSV_LOCK:
        tmp_path = CSV_PATH.with_suffix(".csv.tmp")
        with tmp_path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerow(CSV_HEADERS)
            for rec in records:
                writer.writerow(
                    [
                        rec.get("data", ""),
                        rec.get("local", ""),
                        rec.get("responsavel", ""),
                        rec.get("etiqueta", ""),
                        rec.get("artropode", ""),
                        rec.get("ave", ""),
                        rec.get("mamifero", ""),
                        rec.get("reptil", ""),
                        rec.get("observacao", ""),
                        rec.get("arquivos", ""),
                    ]
                )
        os.replace(tmp_path, CSV_PATH)


def normalize_record_payload(payload):
    etiqueta = str(payload.get("etiqueta", "")).strip()
    data = str(payload.get("data", "")).strip()
    local = str(payload.get("local", "")).strip()
    responsavel = str(payload.get("responsavel", "")).strip()
    observacao = str(payload.get("observacao", "")).strip()

    arquivos_raw = payload.get("arquivos", "")
    if isinstance(arquivos_raw, list):
        arquivos = ", ".join(str(x).strip() for x in arquivos_raw if str(x).strip())
    else:
        arquivos = str(arquivos_raw).strip()

    def parse_qty(val):
        s = str(val if val is not None else "").strip()
        if s == "":
            return 0
        try:
            n = int(float(s))
            return max(0, n)
        except ValueError:
            return 0

    art = parse_qty(payload.get("artropode"))
    ave = parse_qty(payload.get("ave"))
    mam = parse_qty(payload.get("mamifero"))
    rep = parse_qty(payload.get("reptil"))
    nao_reposta = bool(payload.get("nao_reposta", False))

    if nao_reposta:
        art = ave = mam = rep = 0
        if "não reposta" not in observacao.lower():
            observacao = f"Não Reposta | {observacao}" if observacao else "Não Reposta"

    return {
        "data": data,
        "local": local,
        "responsavel": responsavel,
        "etiqueta": etiqueta,
        "artropode": str(art),
        "ave": str(ave),
        "mamifero": str(mam),
        "reptil": str(rep),
        "observacao": observacao,
        "arquivos": arquivos,
    }


def get_root_dir() -> Path:
    if CONFIG_PATH.is_file():
        try:
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            p = Path(cfg.get("root_dir", ""))
            if p.is_dir():
                return p.resolve()
        except Exception:
            pass
    if FOTOS_DIR.is_dir():
        return FOTOS_DIR.resolve()
    return BASE_DIR.resolve()


def set_root_dir(path_str: str) -> Path:
    p = Path(path_str).expanduser().resolve()
    if not p.is_dir():
        raise FileNotFoundError("Pasta não encontrada.")
    CONFIG_PATH.write_text(json.dumps({"root_dir": str(p)}, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def resolve_folder_path(folder_param: str) -> Path:
    raw = (folder_param or "").strip()
    if not raw:
        raise FileNotFoundError("Pasta não informada.")
    p = Path(raw)
    if p.is_absolute() and p.is_dir():
        return p.resolve()
    for base in (get_root_dir(), FOTOS_DIR.resolve(), BASE_DIR.resolve()):
        cand = (base / raw).resolve()
        if cand.is_dir():
            return cand
    raise FileNotFoundError("Pasta não encontrada.")


def safe_resolve_media(folder_param: str, file_name: str) -> Path:
    if not file_name or Path(file_name).name != file_name:
        raise PermissionError("Nome de arquivo inválido.")
    folder_dir = resolve_folder_path(folder_param)
    target = (folder_dir / file_name).resolve()
    if target.parent != folder_dir or not target.is_file():
        raise FileNotFoundError("Arquivo não encontrado")
    if target.suffix.lower() not in (IMAGE_EXTS | VIDEO_EXTS):
        raise PermissionError("Formato não permitido.")
    return target


def render_image_bytes(folder_name: str, file_name: str, mode: str) -> bytes:
    cache_key = f"{folder_name}/{file_name}:{mode}"
    cache = THUMB_CACHE if mode == "thumb" else FULL_CACHE
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    lock = get_decode_lock(cache_key)
    with lock:
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        path = safe_resolve_media(folder_name, file_name)
        ext = path.suffix.lower()

        if mode == "full" and ext in {".jpg", ".jpeg"}:
            with Image.open(path) as img:
                exif = img.getexif()
                orientation = exif.get(274, 1) if exif else 1
                if orientation == 1:
                    data = path.read_bytes()
                    cache.put(cache_key, data)
                    return data

        with Image.open(path) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode != "RGB":
                img = img.convert("RGB")
            if mode == "thumb":
                img.thumbnail((280, 280), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=76)
            else:
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=88)
            data = buf.getvalue()
            cache.put(cache_key, data)
            return data


class AppHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        pass

    def send_json(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_bytes(self, status, content_type, data, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def read_json_body(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/":
            data = INDEX_PATH.read_bytes()
            self.send_bytes(200, "text/html; charset=utf-8", data, {"Cache-Control": "no-store"})
            return

        if path == "/api/folders":
            root_dir = get_root_dir()
            if not root_dir.exists():
                self.send_json(200, {"folders": [], "locais": CANONICAL_LOCAIS, "fotos_dir": str(root_dir), "csv_path": str(CSV_PATH)})
                return
            records = read_records()
            count_by_pair = {}
            for r in records:
                key = (r["data"], r["local"].lower())
                if any(r[k] != "" for k in ("artropode", "ave", "mamifero", "reptil")):
                    count_by_pair[key] = count_by_pair.get(key, 0) + 1

            folders = []
            names = sorted(
                [d.name for d in root_dir.iterdir() if d.is_dir() and not d.name.startswith(".")],
                key=folder_sort_key,
            )
            for name in names:
                fdir = root_dir / name
                media = [
                    p.name
                    for p in fdir.iterdir()
                    if p.is_file() and p.suffix.lower() in (IMAGE_EXTS | VIDEO_EXTS)
                ]
                d_str, l_str = parse_folder_metadata(name)
                rec_count = count_by_pair.get((d_str, l_str.lower()), 0)
                folders.append(
                    {
                        "name": name,
                        "path": str(fdir),
                        "file_count": len(media),
                        "parsed_date": d_str,
                        "parsed_local": l_str,
                        "recorded_count": rec_count,
                    }
                )
            self.send_json(
                200,
                {
                    "folders": folders,
                    "locais": CANONICAL_LOCAIS,
                    "fotos_dir": str(root_dir),
                    "default_fotos_dir": str(FOTOS_DIR),
                    "csv_path": str(CSV_PATH),
                },
            )
            return

        if path == "/api/browse":
            raw_path = qs.get("path", [""])[0].strip()
            try:
                cur = Path(raw_path).resolve() if raw_path else get_root_dir()
                if not cur.is_dir():
                    cur = get_root_dir()
            except Exception:
                cur = get_root_dir()

            records = read_records()
            count_by_pair = {}
            for r in records:
                key = (r["data"], r["local"].lower())
                if any(r[k] != "" for k in ("artropode", "ave", "mamifero", "reptil")):
                    count_by_pair[key] = count_by_pair.get(key, 0) + 1

            skip_names = {".git", "__pycache__", "node_modules"}
            folders = []
            direct_media_count = 0
            try:
                entries = list(cur.iterdir())
            except PermissionError:
                entries = []

            for p in entries:
                if p.is_file() and p.suffix.lower() in (IMAGE_EXTS | VIDEO_EXTS):
                    direct_media_count += 1

            dirs = sorted(
                [p for p in entries if p.is_dir() and p.name not in skip_names and not p.name.startswith(".")],
                key=lambda d: folder_sort_key(d.name),
            )
            for d in dirs:
                media_cnt = 0
                sub_cnt = 0
                try:
                    for item in d.iterdir():
                        if item.is_file() and item.suffix.lower() in (IMAGE_EXTS | VIDEO_EXTS):
                            media_cnt += 1
                        elif item.is_dir() and item.name not in skip_names and not item.name.startswith("."):
                            sub_cnt += 1
                except PermissionError:
                    pass
                d_str, l_str = parse_folder_metadata(d.name)
                rec_count = count_by_pair.get((d_str, l_str.lower()), 0)
                folders.append(
                    {
                        "name": d.name,
                        "path": str(d),
                        "media_count": media_cnt,
                        "subfolder_count": sub_cnt,
                        "parsed_date": d_str,
                        "parsed_local": l_str,
                        "recorded_count": rec_count,
                    }
                )

            breadcrumbs = []
            parts_cur = cur
            chain = []
            while True:
                label = parts_cur.name or str(parts_cur)
                chain.append({"name": label, "path": str(parts_cur)})
                if parts_cur.parent == parts_cur:
                    break
                parts_cur = parts_cur.parent
            breadcrumbs = list(reversed(chain))
            parent_path = str(cur.parent) if cur.parent != cur else ""
            drives = [f"{chr(c)}:\\" for c in range(65, 91) if Path(f"{chr(c)}:\\").exists()]

            self.send_json(
                200,
                {
                    "current_path": str(cur),
                    "parent_path": parent_path,
                    "breadcrumbs": breadcrumbs,
                    "drives": drives,
                    "default_fotos_dir": str(FOTOS_DIR),
                    "root_dir": str(get_root_dir()),
                    "direct_media_count": direct_media_count,
                    "folders": folders,
                },
            )
            return

        if path == "/api/folder":
            folder_param = qs.get("path", [""])[0] or qs.get("name", [""])[0]
            if not folder_param:
                self.send_json(400, {"error": "Pasta não informada"})
                return
            try:
                target = resolve_folder_path(folder_param)
            except FileNotFoundError:
                self.send_json(404, {"error": "Pasta não encontrada"})
                return
            files = []
            for p in sorted(target.iterdir(), key=lambda x: natural_sort_key(x.name)):
                if not p.is_file():
                    continue
                ext = p.suffix.lower()
                if ext in IMAGE_EXTS:
                    kind = "image"
                elif ext in VIDEO_EXTS:
                    kind = "video"
                else:
                    continue
                files.append({"name": p.name, "ext": ext, "kind": kind, "size": p.stat().st_size})
            d_str, l_str = parse_folder_metadata(target.name)
            self.send_json(
                200,
                {
                    "folder": target.name,
                    "folder_path": str(target),
                    "parsed_date": d_str,
                    "parsed_local": l_str,
                    "files": files,
                },
            )
            return

        if path == "/api/image":
            folder = qs.get("folder", [""])[0]
            file_name = qs.get("file", [""])[0]
            mode = qs.get("mode", ["full"])[0]
            if mode not in {"full", "thumb"}:
                mode = "full"
            try:
                data = render_image_bytes(folder, file_name, mode)
                self.send_bytes(
                    200,
                    "image/jpeg",
                    data,
                    {"Cache-Control": "public, max-age=3600"},
                )
            except FileNotFoundError:
                self.send_json(404, {"error": "Imagem não encontrada"})
            except Exception as exc:
                self.send_json(500, {"error": str(exc)})
            return

        if path == "/api/video":
            folder = qs.get("folder", [""])[0]
            file_name = qs.get("file", [""])[0]
            try:
                vpath = safe_resolve_media(folder, file_name)
                ctype = mimetypes.guess_type(str(vpath))[0] or "application/octet-stream"
                data = vpath.read_bytes()
                self.send_bytes(200, ctype, data)
            except FileNotFoundError:
                self.send_json(404, {"error": "Vídeo não encontrado"})
            except Exception as exc:
                self.send_json(500, {"error": str(exc)})
            return

        if path == "/api/records":
            records = read_records()
            self.send_json(200, {"records": records, "csv_path": str(CSV_PATH)})
            return

        if path == "/api/export":
            ensure_csv_exists()
            data = CSV_PATH.read_bytes()
            self.send_bytes(
                200,
                "text/csv; charset=utf-8",
                data,
                {"Content-Disposition": 'attachment; filename="PIBIC - Lagartas(Dados_Ajustados).csv"'},
            )
            return

        self.send_json(404, {"error": "Rota não encontrada"})

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            payload = self.read_json_body()
        except Exception:
            self.send_json(400, {"error": "JSON inválido"})
            return

        if path == "/api/records/add":
            rec = normalize_record_payload(payload)
            if not rec["etiqueta"]:
                self.send_json(400, {"error": "Informe o nome da etiqueta."})
                return
            records = read_records()
            dup_idx = next(
                (
                    i
                    for i, r in enumerate(records)
                    if r["data"] == rec["data"]
                    and r["local"].lower() == rec["local"].lower()
                    and r["etiqueta"].upper() == rec["etiqueta"].upper()
                ),
                None,
            )
            if dup_idx is not None:
                existing = records[dup_idx]
                is_blank = all(existing[k] == "" for k in ("artropode", "ave", "mamifero", "reptil"))
                overwrite = bool(payload.get("overwrite", False))
                if is_blank or overwrite:
                    if not rec["responsavel"] and existing["responsavel"]:
                        rec["responsavel"] = existing["responsavel"]
                    records[dup_idx] = rec
                    write_records(records)
                    updated = read_records()
                    self.send_json(
                        200,
                        {"ok": True, "record": updated[dup_idx], "total": len(updated), "updated_existing": True},
                    )
                    return
                self.send_json(
                    409,
                    {
                        "error": f"{rec['etiqueta']} já está cadastrado para {rec['data']} — {rec['local']}.",
                        "conflict": True,
                        "existing": existing,
                    },
                )
                return

            records.append(rec)
            write_records(records)
            updated = read_records()
            self.send_json(200, {"ok": True, "record": updated[-1], "total": len(updated)})
            return

        if path == "/api/records/update":
            row_id = payload.get("id")
            if not isinstance(row_id, int) or row_id < 1:
                self.send_json(400, {"error": "ID de registro inválido."})
                return
            rec = normalize_record_payload(payload)
            if not rec["etiqueta"]:
                self.send_json(400, {"error": "Informe o nome da etiqueta."})
                return
            records = read_records()
            if row_id > len(records):
                self.send_json(404, {"error": "Registro não encontrado."})
                return
            dup_idx = next(
                (
                    i
                    for i, r in enumerate(records)
                    if i != (row_id - 1)
                    and r["data"] == rec["data"]
                    and r["local"].lower() == rec["local"].lower()
                    and r["etiqueta"].upper() == rec["etiqueta"].upper()
                ),
                None,
            )
            if dup_idx is not None:
                self.send_json(
                    409,
                    {
                        "error": f"Já existe outro registro {rec['etiqueta']} para {rec['data']} — {rec['local']}.",
                        "conflict": True,
                        "existing": records[dup_idx],
                    },
                )
                return
            records[row_id - 1] = rec
            write_records(records)
            updated = read_records()
            self.send_json(200, {"ok": True, "record": updated[row_id - 1], "total": len(updated)})
            return

        if path == "/api/records/delete":
            row_id = payload.get("id")
            if not isinstance(row_id, int) or row_id < 1:
                self.send_json(400, {"error": "ID de registro inválido."})
                return
            records = read_records()
            if row_id > len(records):
                self.send_json(404, {"error": "Registro não encontrado."})
                return
            records.pop(row_id - 1)
            write_records(records)
            updated = read_records()
            self.send_json(200, {"ok": True, "total": len(updated)})
            return

        if path == "/api/browse/pick":
            initial = str(get_root_dir())
            script = (
                "import tkinter as tk, tkinter.filedialog as fd; "
                "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); "
                f"print(fd.askdirectory(initialdir={initial!r}, title='Selecione a pasta onde estão as fotos') or '')"
            )
            try:
                res = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120)
                chosen = res.stdout.strip()
                if not chosen:
                    self.send_json(200, {"ok": False, "cancelled": True})
                    return
                saved = set_root_dir(chosen)
                self.send_json(200, {"ok": True, "path": str(saved)})
            except Exception as exc:
                self.send_json(500, {"error": f"Erro ao abrir seletor de pasta: {exc}"})
            return

        if path == "/api/browse/set_root":
            target_path = str(payload.get("path", "")).strip()
            try:
                saved = set_root_dir(target_path)
                self.send_json(200, {"ok": True, "path": str(saved)})
            except Exception as exc:
                self.send_json(400, {"error": str(exc)})
            return

        if path == "/api/import":
            mode = payload.get("mode", "merge")
            b64 = payload.get("content_base64", "")
            if not b64:
                self.send_json(400, {"error": "Nenhum arquivo enviado."})
                return
            try:
                raw_bytes = base64.b64decode(b64)
                imported, fmt = parse_imported_csv(raw_bytes)
            except Exception as exc:
                self.send_json(400, {"error": f"Falha ao ler CSV: {exc}"})
                return

            backup_csv_once()
            if mode == "replace":
                write_records(imported)
                updated = read_records()
                self.send_json(
                    200,
                    {
                        "ok": True,
                        "format": fmt,
                        "imported": len(imported),
                        "added": len(imported),
                        "updated": 0,
                        "total": len(updated),
                    },
                )
                return

            existing = read_records()
            index_by_key = {}
            for i, rec in enumerate(existing):
                if rec["etiqueta"]:
                    key = (rec["etiqueta"].lower(), rec["data"], rec["local"].lower(), rec["responsavel"].lower())
                    index_by_key[key] = i

            added = 0
            updated_count = 0
            for rec in imported:
                key = (rec["etiqueta"].lower(), rec["data"], rec["local"].lower(), rec["responsavel"].lower())
                if rec["etiqueta"] and key in index_by_key:
                    idx = index_by_key[key]
                    if not rec["arquivos"] and existing[idx]["arquivos"]:
                        rec["arquivos"] = existing[idx]["arquivos"]
                    existing[idx] = rec
                    updated_count += 1
                else:
                    existing.append(rec)
                    if rec["etiqueta"]:
                        index_by_key[key] = len(existing) - 1
                    added += 1

            write_records(existing)
            final_records = read_records()
            self.send_json(
                200,
                {
                    "ok": True,
                    "format": fmt,
                    "imported": len(imported),
                    "added": added,
                    "updated": updated_count,
                    "total": len(final_records),
                },
            )
            return

        self.send_json(404, {"error": "Rota não encontrada"})


def find_free_port(start_port=8765):
    for port in range(start_port, start_port + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return start_port


def main():
    auto_bootstrap_workspace()
    backup_csv_once()
    port = find_free_port(8765)
    server = ThreadingHTTPServer(("127.0.0.1", port), AppHandler)
    url = f"http://127.0.0.1:{port}"
    print(f"Servidor rodando em: {url}", flush=True)
    print(f"Planilha conectada: {CSV_PATH}", flush=True)
    print("Mantenha esta janela aberta enquanto usa a interface. Pressione Ctrl+C para encerrar.", flush=True)
    if "--no-browser" not in sys.argv:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor encerrado.")
        server.server_close()


if __name__ == "__main__":
    main()

"""Separate SQLite store for Kailash Automobiles stock."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .money import now_iso

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

COOKIE_NAME = "kailash_admin"
MAX_AGE_SECONDS = 60 * 60 * 24 * 14

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS parts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    part_number TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL,
    hsn TEXT NOT NULL DEFAULT '',
    qty_on_hand REAL NOT NULL DEFAULT 0,
    last_rate_paise INTEGER NOT NULL DEFAULT 0,
    make TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    make_year TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS imports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    filename TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    status TEXT NOT NULL,
    supplier_name TEXT NOT NULL DEFAULT '',
    supplier_gstin TEXT NOT NULL DEFAULT '',
    invoice_no TEXT NOT NULL DEFAULT '',
    invoice_date TEXT NOT NULL DEFAULT '',
    grand_total_paise INTEGER NOT NULL DEFAULT 0,
    parsed_json TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    posted_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS purchase_invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    import_id INTEGER NOT NULL,
    supplier_name TEXT NOT NULL,
    supplier_gstin TEXT NOT NULL,
    invoice_no TEXT NOT NULL,
    invoice_date TEXT NOT NULL,
    grand_total_paise INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE (supplier_gstin, invoice_no)
);
CREATE TABLE IF NOT EXISTS purchase_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL,
    part_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    part_number TEXT NOT NULL,
    description TEXT NOT NULL,
    qty REAL NOT NULL,
    rate_paise INTEGER NOT NULL,
    amount_paise INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS stock_movements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    part_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    movement_type TEXT NOT NULL,
    ref_type TEXT NOT NULL,
    ref_id INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS part_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token TEXT NOT NULL UNIQUE,
    customer_name TEXT NOT NULL DEFAULT '',
    customer_phone TEXT NOT NULL DEFAULT '',
    make TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    make_year TEXT NOT NULL DEFAULT '',
    part_name TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    photo_path TEXT NOT NULL DEFAULT '',
    photo_type TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS catalogues (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    make TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    filename TEXT NOT NULL DEFAULT '',
    stored_path TEXT NOT NULL DEFAULT '',
    file_type TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
"""


def db_path() -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR / "kailash.db"


def invoice_dir() -> Path:
    path = DATA_DIR / "kailash_invoices"
    path.mkdir(parents=True, exist_ok=True)
    return path


def request_photo_dir() -> Path:
    path = DATA_DIR / "kailash_requests"
    path.mkdir(parents=True, exist_ok=True)
    return path


def catalogue_dir() -> Path:
    path = DATA_DIR / "kailash_catalogues"
    path.mkdir(parents=True, exist_ok=True)
    return path


PART_COLUMNS = {
    "make": "TEXT NOT NULL DEFAULT ''",
    "model": "TEXT NOT NULL DEFAULT ''",
    "make_year": "TEXT NOT NULL DEFAULT ''",
    "category": "TEXT NOT NULL DEFAULT ''",
}

VEHICLE_HINTS = (
    ("MARSHAL", "Mahindra", "Marshal"),
    ("XUV", "Mahindra", "XUV"),
    ("JEETO", "Mahindra", "Jeeto"),
    ("SUPRO", "Mahindra", "Supro"),
    ("MAXXIMO", "Mahindra", "Maxximo"),
    ("MXM", "Mahindra", "Maxximo"),
    ("SPRO", "Mahindra", "Supro"),
    ("JEE", "Mahindra", "Jeeto"),
    ("JET", "Mahindra", "Jeeto"),
    ("SUP", "Mahindra", "Supro"),
    ("JE", "Mahindra", "Jeeto"),
)

CATEGORY_HINTS = (
    ("Brakes", ("BRK", "BRAKE", "PAD ASSY", "LINING", "WHEEL CLY", "WHEEL CYLINDER")),
    ("Filters", ("FILTER", "FLTER")),
    ("Cooling", ("WATER PUMP", "RAD.", "RAD ", "HOSE", "THERMOSTAT")),
    ("Suspension", ("UPPER ARM", "STRUT", "SUSPENSION")),
    ("Clutch", ("SYN.", "SYN ", "CLUTCH")),
    ("Electrical", ("PWR WINDOW", "REG.ELEC", "OIL SWITCH", "SWITCH")),
    ("Body", ("LOCK", "BACK DOOR", "DOOR")),
    ("Consumables", ("O RING", "O-RING", "SLNG RING", "SEAL")),
    ("Oils", ("ENGINE OIL", "GEAR OIL", "CASTROL", "SHELL", "LUBRICANT", "20W40", "15W40", "5W30", "5W40")),
    ("Engine", ("HLA", "ENGINE")),
)


def classify_part(description: str) -> dict[str, str]:
    text = f" {(description or '').upper()} "
    models: list[str] = []
    make = ""
    for hint, hint_make, hint_model in VEHICLE_HINTS:
        token = f" {hint} "
        compact = text.replace("/", " ").replace("-", " ").replace(",", " ")
        if token in f" {compact} " or hint in text.replace("/", " ").split():
            make = hint_make
            if hint_model not in models:
                models.append(hint_model)
    category = ""
    upper = (description or "").upper()
    for name, hints in CATEGORY_HINTS:
        if any(_hint_in(upper, hint) for hint in hints):
            category = name
            break
    return {"make": make, "model": ", ".join(models), "category": category}


def _hint_in(text: str, hint: str) -> bool:
    if any(mark in hint for mark in (" ", ".", "-", "/")):
        return hint in text
    return re.search(rf"(^|[^A-Z0-9]){re.escape(hint)}([^A-Z0-9]|$)", text) is not None


def _ensure_part_columns(conn: sqlite3.Connection) -> None:
    existing = {row[1] for row in conn.execute("PRAGMA table_info(parts)")}
    for name, decl in PART_COLUMNS.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE parts ADD COLUMN {name} {decl}")
    rows = conn.execute(
        "SELECT id, description, make, model, category FROM parts"
    ).fetchall()
    for row in rows:
        guessed = classify_part(row["description"])
        make = row["make"] or guessed["make"]
        model = row["model"] or guessed["model"]
        category = row["category"] or guessed["category"]
        if (make, model, category) != (row["make"], row["model"], row["category"]):
            conn.execute(
                "UPDATE parts SET make = ?, model = ?, category = ? WHERE id = ?",
                (make, model, category, row["id"]),
            )


def connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    _ensure_part_columns(conn)
    conn.commit()
    return conn


@contextmanager
def connection():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_setting(conn: sqlite3.Connection, key: str) -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else ""


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def password_is_set(conn: sqlite3.Connection) -> bool:
    return bool(get_setting(conn, "admin_password"))


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or os.urandom(16).hex()
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 180_000)
    return f"{salt}${digest.hex()}"


def password_matches(stored: str, candidate: str) -> bool:
    if not stored or "$" not in stored:
        return False
    salt, _, _rest = stored.partition("$")
    return hmac.compare_digest(hash_password(candidate, salt), stored)


def session_secret(conn: sqlite3.Connection) -> str:
    secret = get_setting(conn, "session_secret")
    if not secret:
        secret = os.urandom(24).hex()
        set_setting(conn, "session_secret", secret)
    return secret


def make_session(conn: sqlite3.Connection) -> str:
    secret = session_secret(conn)
    stamp = now_iso()
    sig = hmac.new(secret.encode(), stamp.encode(), hashlib.sha256).hexdigest()
    return f"{stamp}.{sig}"


def session_ok(conn: sqlite3.Connection, token: str) -> bool:
    if not token or "." not in token:
        return False
    stamp, _, sig = token.partition(".")
    secret = get_setting(conn, "session_secret")
    if not secret:
        return False
    expected = hmac.new(secret.encode(), stamp.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)


def stock_rows(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT p.id, p.part_number, p.description, p.hsn, p.qty_on_hand, p.last_rate_paise,
               p.make, p.model, p.make_year, p.category, p.updated_at
        FROM parts p
        WHERE EXISTS (
            SELECT 1
            FROM stock_movements m
            WHERE m.part_id = p.id
              AND m.movement_type = 'purchase'
        )
        ORDER BY p.part_number
        """
    ).fetchall()
    return [dict(row) for row in rows]


def _year_matches(stored: str, wanted: str) -> bool:
    wanted = (wanted or "").strip()
    stored = (stored or "").strip()
    if not wanted or not stored:
        return True
    if "-" in stored:
        start, _, end = stored.partition("-")
        try:
            return int(start) <= int(wanted) <= int(end)
        except ValueError:
            return wanted in stored
    return stored == wanted


def _model_matches(stored: str, wanted: str) -> bool:
    wanted = (wanted or "").strip().lower()
    if not wanted:
        return True
    models = [item.strip().lower() for item in (stored or "").split(",") if item.strip()]
    return wanted in models


def public_stock_rows(
    conn: sqlite3.Connection,
    query: str = "",
    make: str = "",
    model: str = "",
    year: str = "",
    category: str = "",
) -> list[dict]:
    query = (query or "").strip()
    make = (make or "").strip()
    model = (model or "").strip()
    year = (year or "").strip()
    category = (category or "").strip()
    if not any((query, make, model, year, category)):
        return []
    rows = conn.execute(
        """
        SELECT p.part_number, p.description, p.qty_on_hand, p.make, p.model, p.make_year, p.category
        FROM parts p
        WHERE EXISTS (
            SELECT 1
            FROM stock_movements m
            WHERE m.part_id = p.id
              AND m.movement_type = 'purchase'
        )
        ORDER BY p.description, p.part_number
        """
    ).fetchall()
    needle = query.lower()
    grouped: dict[str, dict] = {}
    for row in rows:
        name = (row["description"] or "").strip() or "Part"
        haystack = f"{name} {row['part_number'] or ''} {row['category'] or ''} {row['make'] or ''} {row['model'] or ''}".lower()
        if needle and needle not in haystack:
            continue
        if make and (row["make"] or "").strip().lower() != make.lower():
            continue
        if model and not _model_matches(row["model"] or "", model):
            continue
        if year and not _year_matches(row["make_year"] or "", year):
            continue
        if category and (row["category"] or "").strip().lower() != category.lower():
            continue
        fitment = " ".join(part for part in (row["make"], row["model"], row["make_year"]) if part)
        item = grouped.setdefault(
            name,
            {
                "name": name,
                "available": False,
                "category": row["category"] or "",
                "make": row["make"] or "",
                "fitment": fitment,
                "year_recorded": bool((row["make_year"] or "").strip()),
            },
        )
        if float(row["qty_on_hand"] or 0) > 0:
            item["available"] = True
        if not item["fitment"] and fitment:
            item["fitment"] = fitment
        if row["make_year"]:
            item["year_recorded"] = True
    return sorted(grouped.values(), key=lambda item: item["name"].lower())


def update_part_fitment(
    conn: sqlite3.Connection,
    part_id: int,
    make: str,
    model: str,
    make_year: str,
    category: str,
) -> None:
    conn.execute(
        """
        UPDATE parts
        SET make = ?, model = ?, make_year = ?, category = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            (make or "").strip(),
            (model or "").strip(),
            (make_year or "").strip(),
            (category or "").strip(),
            now_iso(),
            part_id,
        ),
    )


def recent_imports(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT id, filename, status, supplier_name, invoice_no, invoice_date, created_at, posted_at, error
        FROM imports
        ORDER BY id DESC
        LIMIT 20
        """
    ).fetchall()
    return [dict(row) for row in rows]


def invoice_already_posted(conn: sqlite3.Connection, supplier_gstin: str, invoice_no: str) -> bool:
    if not invoice_no:
        return False
    row = conn.execute(
        "SELECT id FROM purchase_invoices WHERE supplier_gstin = ? AND invoice_no = ?",
        (supplier_gstin, invoice_no),
    ).fetchone()
    return row is not None


def post_import(conn: sqlite3.Connection, import_id: int, parsed: dict) -> None:
    if invoice_already_posted(conn, parsed.get("supplier_gstin") or "", parsed.get("invoice_no") or ""):
        raise ValueError("This purchase invoice is already in stock.")
    if not parsed.get("lines"):
        raise ValueError("No invoice lines were found in the PDF.")
    stamp = now_iso()
    cur = conn.execute(
        """
        INSERT INTO purchase_invoices(
            import_id, supplier_name, supplier_gstin, invoice_no, invoice_date, grand_total_paise, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            import_id,
            parsed.get("supplier_name") or "",
            parsed.get("supplier_gstin") or "",
            parsed.get("invoice_no") or "",
            parsed.get("invoice_date") or "",
            int(parsed.get("grand_total_paise") or 0),
            stamp,
        ),
    )
    invoice_id = int(cur.lastrowid)
    for line in parsed["lines"]:
        part_number = line["part_number"]
        existing = conn.execute(
            "SELECT id, qty_on_hand FROM parts WHERE part_number = ?",
            (part_number,),
        ).fetchone()
        guessed = classify_part(line["description"])
        if existing:
            part_id = int(existing["id"])
            conn.execute(
                """
                UPDATE parts
                SET description = ?, hsn = ?, qty_on_hand = qty_on_hand + ?, last_rate_paise = ?,
                    make = CASE WHEN make = '' THEN ? ELSE make END,
                    model = CASE WHEN model = '' THEN ? ELSE model END,
                    category = CASE WHEN category = '' THEN ? ELSE category END,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    line["description"],
                    line.get("hsn") or "",
                    float(line["qty"]),
                    int(line["rate_paise"]),
                    guessed["make"],
                    guessed["model"],
                    guessed["category"],
                    stamp,
                    part_id,
                ),
            )
        else:
            cur = conn.execute(
                """
                INSERT INTO parts(
                    part_number, description, hsn, qty_on_hand, last_rate_paise,
                    make, model, make_year, category, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, ?)
                """,
                (
                    part_number,
                    line["description"],
                    line.get("hsn") or "",
                    float(line["qty"]),
                    int(line["rate_paise"]),
                    guessed["make"],
                    guessed["model"],
                    guessed["category"],
                    stamp,
                ),
            )
            part_id = int(cur.lastrowid)
        conn.execute(
            """
            INSERT INTO purchase_lines(
                invoice_id, part_id, line_no, part_number, description, qty, rate_paise, amount_paise
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                invoice_id,
                part_id,
                int(line["line_no"]),
                part_number,
                line["description"],
                float(line["qty"]),
                int(line["rate_paise"]),
                int(line["amount_paise"]),
            ),
        )
        conn.execute(
            """
            INSERT INTO stock_movements(part_id, qty, movement_type, ref_type, ref_id, created_at)
            VALUES (?, ?, 'purchase', 'purchase_invoice', ?, ?)
            """,
            (part_id, float(line["qty"]), invoice_id, stamp),
        )
    conn.execute(
        "UPDATE imports SET status = 'posted', posted_at = ?, error = '' WHERE id = ?",
        (stamp, import_id),
    )


def save_part_request(
    conn: sqlite3.Connection,
    *,
    token: str,
    customer_name: str,
    customer_phone: str,
    make: str,
    model: str,
    make_year: str,
    part_name: str,
    notes: str,
    photo_path: str,
    photo_type: str,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO part_requests(
            token, customer_name, customer_phone, make, model, make_year,
            part_name, notes, photo_path, photo_type, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            token,
            customer_name,
            customer_phone,
            make,
            model,
            make_year,
            part_name,
            notes,
            photo_path,
            photo_type,
            now_iso(),
        ),
    )
    return int(cur.lastrowid)


def part_request_by_token(conn: sqlite3.Connection, token: str):
    return conn.execute(
        "SELECT * FROM part_requests WHERE token = ?",
        (token,),
    ).fetchone()


def recent_part_requests(conn: sqlite3.Connection, limit: int = 20):
    return conn.execute(
        "SELECT * FROM part_requests ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall()


def save_catalogue(
    conn: sqlite3.Connection,
    *,
    make: str,
    model: str,
    title: str,
    filename: str,
    stored_path: str,
    file_type: str,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO catalogues(make, model, title, filename, stored_path, file_type, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (make, model, title, filename, stored_path, file_type, now_iso()),
    )
    return int(cur.lastrowid)


def catalogue_rows(conn: sqlite3.Connection, make: str = "", model: str = ""):
    sql = "SELECT * FROM catalogues WHERE 1=1"
    args: list[str] = []
    if make:
        sql += " AND make = ?"
        args.append(make)
    if model:
        sql += " AND model LIKE ?"
        args.append(f"%{model}%")
    sql += " ORDER BY make, model, id DESC"
    return conn.execute(sql, args).fetchall()


def catalogue_by_id(conn: sqlite3.Connection, catalogue_id: int):
    return conn.execute("SELECT * FROM catalogues WHERE id = ?", (catalogue_id,)).fetchone()


def delete_catalogue(conn: sqlite3.Connection, catalogue_id: int):
    row = catalogue_by_id(conn, catalogue_id)
    if row is None:
        return None
    conn.execute("DELETE FROM catalogues WHERE id = ?", (catalogue_id,))
    return row

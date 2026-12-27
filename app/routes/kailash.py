"""Kailash Automobiles public page helpers and stock admin."""
from __future__ import annotations

import json
import secrets
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse

from ..kailash_invoice import parse_purchase_pdf
from ..kailash_store import (
    COOKIE_NAME,
    MAX_AGE_SECONDS,
    catalogue_by_id,
    catalogue_dir,
    catalogue_rows,
    connection,
    delete_catalogue,
    hash_password,
    invoice_already_posted,
    invoice_dir,
    make_session,
    password_is_set,
    password_matches,
    part_request_by_token,
    post_import,
    public_stock_rows,
    recent_imports,
    recent_part_requests,
    request_photo_dir,
    save_catalogue,
    save_part_request,
    session_ok,
    set_setting,
    stock_rows,
    update_part_fitment,
)
from ..money import now_iso

router = APIRouter()
MAX_PDF_BYTES = 8 * 1024 * 1024
MAX_PHOTO_BYTES = 6 * 1024 * 1024
MAX_CATALOGUE_BYTES = 25 * 1024 * 1024
CATALOGUE_MAKES = (
    "Mahindra",
    "Tata",
    "Maruti",
    "Hyundai",
    "Toyota",
    "Honda",
    "Ashok Leyland",
    "Oils",
    "Other",
)
SHOP_WHATSAPP = "919980000778"
PHOTO_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}


def _templates():
    from ..main import templates

    return templates


def _admin_ok(request: Request) -> bool:
    token = request.cookies.get(COOKIE_NAME) or ""
    with connection() as conn:
        return session_ok(conn, token)


def _login_redirect() -> RedirectResponse:
    return RedirectResponse("/kailash/admin/login", status_code=303)


def _page(request: Request, template: str, **context) -> HTMLResponse:
    context.setdefault("shop_name", "Kailash Automobiles")
    return _templates().TemplateResponse(request, template, context)


def _photo_kind(data: bytes) -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


def _clean(value: str, limit: int) -> str:
    return " ".join((value or "").split())[:limit]


@router.post("/kailash/request-part")
async def public_request_part(
    request: Request,
    customer_name: str = Form(""),
    customer_phone: str = Form(""),
    make: str = Form(""),
    model: str = Form(""),
    make_year: str = Form(""),
    part_name: str = Form(""),
    notes: str = Form(""),
    photo: UploadFile = File(...),
):
    customer_name = _clean(customer_name, 80)
    customer_phone = _clean(customer_phone, 20)
    make = _clean(make, 40)
    model = _clean(model, 40)
    make_year = _clean(make_year, 8)
    part_name = _clean(part_name, 120)
    notes = _clean(notes, 400)
    if not customer_phone or not part_name:
        return JSONResponse(
            {"ok": False, "error": "Enter your phone number and the part you need."},
            status_code=400,
        )
    data = await photo.read()
    kind = _photo_kind(data)
    if not kind:
        return JSONResponse(
            {"ok": False, "error": "Upload a photo of the spare as JPG, PNG, or WEBP."},
            status_code=400,
        )
    if len(data) > MAX_PHOTO_BYTES:
        return JSONResponse(
            {"ok": False, "error": "The photo is larger than 6 MB."},
            status_code=400,
        )
    token = secrets.token_urlsafe(16)
    stored = request_photo_dir() / f"{token}{PHOTO_TYPES[kind]}"
    stored.write_bytes(data)
    with connection() as conn:
        save_part_request(
            conn,
            token=token,
            customer_name=customer_name,
            customer_phone=customer_phone,
            make=make,
            model=model,
            make_year=make_year,
            part_name=part_name,
            notes=notes,
            photo_path=str(stored),
            photo_type=kind,
        )
    photo_url = str(request.base_url).rstrip("/") + f"/kailash/request-photo/{token}"
    lines = [
        "Hi Kailash Automobiles, I need a spare part.",
        f"Part: {part_name}",
    ]
    vehicle = " ".join(bit for bit in (make, model, make_year) if bit)
    if vehicle:
        lines.append(f"Vehicle: {vehicle}")
    if customer_name:
        lines.append(f"Name: {customer_name}")
    lines.append(f"Phone: {customer_phone}")
    if notes:
        lines.append(f"Note: {notes}")
    lines.append(f"Photo: {photo_url}")
    message = "\n".join(lines)
    whatsapp_url = (
        f"https://wa.me/{SHOP_WHATSAPP}?text="
        + quote(message)
    )
    return JSONResponse(
        {
            "ok": True,
            "photo_url": photo_url,
            "whatsapp_url": whatsapp_url,
            "message": message,
        }
    )


@router.get("/kailash/request-photo/{token}")
def public_request_photo(token: str):
    with connection() as conn:
        row = part_request_by_token(conn, token)
    if row is None:
        return JSONResponse({"ok": False, "error": "Photo not found."}, status_code=404)
    path = Path(row["photo_path"])
    if not path.is_file():
        return JSONResponse({"ok": False, "error": "Photo not found."}, status_code=404)
    return FileResponse(path, media_type=row["photo_type"] or "image/jpeg")


@router.get("/kailash/availability")
def public_availability(
    q: str = "",
    make: str = "",
    model: str = "",
    year: str = "",
    category: str = "",
):
    with connection() as conn:
        items = public_stock_rows(conn, q, make, model, year, category)
    return JSONResponse({"items": items, "count": len(items)})


@router.get("/kailash/admin/login", response_class=HTMLResponse)
def admin_login_form(request: Request):
    if _admin_ok(request):
        return RedirectResponse("/kailash/admin", status_code=303)
    with connection() as conn:
        needs_setup = not password_is_set(conn)
    return _page(request, "kailash_admin_login.html", needs_setup=needs_setup, error="")


@router.post("/kailash/admin/login")
def admin_login(
    request: Request,
    password: str = Form(...),
    password2: str = Form(""),
):
    password = password or ""
    with connection() as conn:
        needs_setup = not password_is_set(conn)
        if needs_setup:
            if len(password) < 6 or password != password2:
                return _page(
                    request,
                    "kailash_admin_login.html",
                    needs_setup=True,
                    error="Set a password of at least 6 characters, and type it twice.",
                )
            set_setting(conn, "admin_password", hash_password(password))
        elif not password_matches(
            conn.execute("SELECT value FROM settings WHERE key = 'admin_password'").fetchone()["value"],
            password,
        ):
            return _page(
                request,
                "kailash_admin_login.html",
                needs_setup=False,
                error="Wrong password.",
            )
        token = make_session(conn)
    response = RedirectResponse("/kailash/admin", status_code=303)
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return response


@router.get("/kailash/admin/logout")
def admin_logout():
    response = RedirectResponse("/kailash/admin/login", status_code=303)
    response.delete_cookie(COOKIE_NAME, path="/")
    return response


@router.get("/kailash/admin", response_class=HTMLResponse)
def admin_home(request: Request):
    if not _admin_ok(request):
        return _login_redirect()
    with connection() as conn:
        stock = stock_rows(conn)
        imports = recent_imports(conn)
        requests = recent_part_requests(conn)
        catalogues = catalogue_rows(
            conn,
            request.query_params.get("make", "").strip(),
            request.query_params.get("model", "").strip(),
        )
    qty_total = sum(float(row["qty_on_hand"]) for row in stock)
    return _page(
        request,
        "kailash_admin.html",
        stock=stock,
        imports=imports,
        requests=requests,
        catalogues=catalogues,
        catalogue_makes=CATALOGUE_MAKES,
        catalogue_make=request.query_params.get("make", "").strip(),
        catalogue_model=request.query_params.get("model", "").strip(),
        part_count=len(stock),
        qty_total=qty_total,
        flash=request.query_params.get("flash", ""),
        level=request.query_params.get("level", "ok"),
    )


@router.post("/kailash/admin/parts/{part_id}")
def admin_part_fitment(
    request: Request,
    part_id: int,
    make: str = Form(""),
    model: str = Form(""),
    make_year: str = Form(""),
    category: str = Form(""),
):
    if not _admin_ok(request):
        return _login_redirect()
    with connection() as conn:
        update_part_fitment(conn, part_id, make, model, make_year, category)
    return RedirectResponse("/kailash/admin?flash=Part+fitment+saved.", status_code=303)


def _catalogue_kind(filename: str, data: bytes) -> tuple[str, str]:
    lower = filename.lower()
    if data.startswith(b"%PDF") or lower.endswith(".pdf"):
        if data.startswith(b"%PDF"):
            return "application/pdf", ".pdf"
        return "", ""
    kind = _photo_kind(data)
    if kind:
        return kind, PHOTO_TYPES[kind]
    return "", ""


@router.post("/kailash/admin/catalogues")
async def admin_catalogue_upload(
    request: Request,
    make: str = Form(""),
    model: str = Form(""),
    title: str = Form(""),
    catalogue: UploadFile = File(...),
):
    if not _admin_ok(request):
        return _login_redirect()
    make = _clean(make, 40)
    model = _clean(model, 40)
    title = _clean(title, 120)
    filename = Path(catalogue.filename or "catalogue").name
    data = await catalogue.read()
    file_type, suffix = _catalogue_kind(filename, data)
    if make not in CATALOGUE_MAKES:
        return RedirectResponse("/kailash/admin?flash=Pick+the+brand+for+this+catalogue.&level=err", status_code=303)
    if not file_type:
        return RedirectResponse("/kailash/admin?flash=Upload+a+PDF+or+photo+catalogue.&level=err", status_code=303)
    if len(data) > MAX_CATALOGUE_BYTES:
        return RedirectResponse("/kailash/admin?flash=Catalogue+is+larger+than+25+MB.&level=err", status_code=303)
    stored = catalogue_dir() / f"{secrets.token_hex(8)}{suffix}"
    stored.write_bytes(data)
    with connection() as conn:
        save_catalogue(
            conn,
            make=make,
            model=model,
            title=title or filename,
            filename=filename,
            stored_path=str(stored),
            file_type=file_type,
        )
    return RedirectResponse("/kailash/admin?flash=Catalogue+saved+in+the+repository.", status_code=303)


@router.get("/kailash/admin/catalogues/{catalogue_id}")
def admin_catalogue_file(request: Request, catalogue_id: int):
    if not _admin_ok(request):
        return _login_redirect()
    with connection() as conn:
        row = catalogue_by_id(conn, catalogue_id)
    if row is None:
        return RedirectResponse("/kailash/admin?flash=Catalogue+not+found.&level=err", status_code=303)
    path = Path(row["stored_path"])
    if not path.is_file():
        return RedirectResponse("/kailash/admin?flash=Catalogue+file+is+missing.&level=err", status_code=303)
    return FileResponse(
        path,
        media_type=row["file_type"] or "application/octet-stream",
        filename=row["filename"] or path.name,
    )


@router.post("/kailash/admin/catalogues/{catalogue_id}/delete")
def admin_catalogue_delete(request: Request, catalogue_id: int):
    if not _admin_ok(request):
        return _login_redirect()
    with connection() as conn:
        row = delete_catalogue(conn, catalogue_id)
    if row is None:
        return RedirectResponse("/kailash/admin?flash=Catalogue+not+found.&level=err", status_code=303)
    path = Path(row["stored_path"])
    if path.is_file():
        path.unlink()
    return RedirectResponse("/kailash/admin?flash=Catalogue+removed.", status_code=303)


@router.post("/kailash/admin/upload")
async def admin_upload(request: Request, pdf: UploadFile = File(...)):
    if not _admin_ok(request):
        return _login_redirect()
    filename = Path(pdf.filename or "invoice.pdf").name
    data = await pdf.read()
    if not filename.lower().endswith(".pdf") or not data.startswith(b"%PDF"):
        return RedirectResponse("/kailash/admin?flash=Upload+a+PDF+purchase+invoice.&level=err", status_code=303)
    if len(data) > MAX_PDF_BYTES:
        return RedirectResponse("/kailash/admin?flash=PDF+is+larger+than+8+MB.&level=err", status_code=303)

    stored = invoice_dir() / f"{secrets.token_hex(8)}.pdf"
    stored.write_bytes(data)
    error = ""
    parsed = {}
    try:
        parsed = parse_purchase_pdf(data)
        if not parsed.get("lines"):
            error = "Could not pick invoice lines from this PDF."
        elif not parsed.get("invoice_no"):
            error = "Could not read the invoice number."
    except Exception as exc:
        error = f"Could not read the PDF: {exc}"

    with connection() as conn:
        status = "failed" if error else "parsed"
        if not error and invoice_already_posted(
            conn, parsed.get("supplier_gstin") or "", parsed.get("invoice_no") or ""
        ):
            status = "duplicate"
            error = "This purchase invoice is already in stock."
        cur = conn.execute(
            """
            INSERT INTO imports(
                filename, stored_path, status, supplier_name, supplier_gstin, invoice_no,
                invoice_date, grand_total_paise, parsed_json, error, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                filename,
                str(stored),
                status,
                parsed.get("supplier_name") or "",
                parsed.get("supplier_gstin") or "",
                parsed.get("invoice_no") or "",
                parsed.get("invoice_date") or "",
                int(parsed.get("grand_total_paise") or 0),
                json.dumps(parsed),
                error,
                now_iso(),
            ),
        )
        import_id = int(cur.lastrowid)
    return RedirectResponse(f"/kailash/admin/imports/{import_id}", status_code=303)


@router.get("/kailash/admin/imports/{import_id}", response_class=HTMLResponse)
def admin_import(request: Request, import_id: int):
    if not _admin_ok(request):
        return _login_redirect()
    with connection() as conn:
        row = conn.execute("SELECT * FROM imports WHERE id = ?", (import_id,)).fetchone()
    if row is None:
        return RedirectResponse("/kailash/admin?flash=Invoice+upload+not+found.&level=err", status_code=303)
    parsed = json.loads(row["parsed_json"] or "{}")
    return _page(request, "kailash_import.html", item=dict(row), parsed=parsed)


@router.post("/kailash/admin/imports/{import_id}/confirm")
def admin_confirm(request: Request, import_id: int):
    if not _admin_ok(request):
        return _login_redirect()
    with connection() as conn:
        row = conn.execute("SELECT * FROM imports WHERE id = ?", (import_id,)).fetchone()
        if row is None:
            return RedirectResponse("/kailash/admin?flash=Invoice+upload+not+found.&level=err", status_code=303)
        if row["status"] == "posted":
            return RedirectResponse("/kailash/admin?flash=This+invoice+is+already+in+stock.", status_code=303)
        parsed = json.loads(row["parsed_json"] or "{}")
        try:
            post_import(conn, import_id, parsed)
        except ValueError as exc:
            conn.execute(
                "UPDATE imports SET status = 'failed', error = ? WHERE id = ?",
                (str(exc), import_id),
            )
            return RedirectResponse(
                f"/kailash/admin/imports/{import_id}",
                status_code=303,
            )
    return RedirectResponse(
        "/kailash/admin?flash=Purchase+invoice+added.+Stock+updated.",
        status_code=303,
    )

"""Read a supplier purchase-invoice PDF and pick the stock lines."""
from __future__ import annotations

import re
from io import BytesIO

from pypdf import PdfReader

LINE_RE = re.compile(
    r"^\s*(\d+)\s*[│|]\s*(\S+)\s+(.+?)\s*[│|]\s*(\d{4,8})\s*[│|]\s*"
    r"([\d.]+)\s*[│|]\s*([^│|]*)\s*[│|]\s*([\d,.]+)\s*[│|]\s*"
    r"([\d.]+)\s*[│|]\s*([\d.]+)\s*[│|]\s*([\d,.]+)\s*$"
)


def extract_pdf_text(data: bytes) -> str:
    reader = PdfReader(BytesIO(data))
    pages = []
    for page in reader.pages:
        pages.append(page.extract_text() or "")
    return "\n".join(pages)


def _money_paise(raw: str) -> int:
    return int(round(float(raw.replace(",", "")) * 100))


def _qty(raw: str) -> float:
    return float(raw.replace(",", ""))


def parse_purchase_invoice(text: str) -> dict:
    supplier_gstin = ""
    buyer_gstin = ""
    gstins = re.findall(r"GSTIN\s*:?\s*([0-9A-Z]{15})", text)
    if gstins:
        supplier_gstin = gstins[0]
    if len(gstins) > 1:
        buyer_gstin = gstins[1]

    invoice_no = ""
    match = re.search(r"INV NO\s*:\s*([A-Z0-9]+)\s*-\s*(\d+)", text)
    if match:
        invoice_no = f"{match.group(1)}-{match.group(2)}"
    else:
        match = re.search(r"INV NO\s*:\s*([A-Z0-9 \-]+)", text)
        if match:
            invoice_no = re.sub(r"\s+", "", match.group(1))

    invoice_date = ""
    match = re.search(r"INV DATE\s*:\s*(\d{2}-\d{2}-\d{4})", text)
    if match:
        invoice_date = match.group(1)

    supplier_name = ""
    match = re.search(r"For\s+([A-Z0-9 .&]+)", text)
    if match:
        supplier_name = match.group(1).strip()

    buyer_name = ""
    match = re.search(r"M/S\s+([A-Z0-9 .]+)", text)
    if match:
        buyer_name = match.group(1).strip()

    grand_total_paise = 0
    match = re.search(r"Rupees .+?\s+([\d,]+\.\d{2})\s*$", text, re.M)
    if match:
        grand_total_paise = _money_paise(match.group(1))

    lines = []
    seen = set()
    for raw in text.splitlines():
        found = LINE_RE.match(raw)
        if not found:
            continue
        line_no = int(found.group(1))
        if line_no in seen:
            continue
        seen.add(line_no)
        part_number = found.group(2).strip().upper()
        description = re.sub(r"\s+", " ", found.group(3)).strip()
        lines.append(
            {
                "line_no": line_no,
                "part_number": part_number,
                "description": description,
                "hsn": found.group(4),
                "qty": _qty(found.group(5)),
                "rate_paise": _money_paise(found.group(7)),
                "discount_pct": float(found.group(8)),
                "gst_pct": float(found.group(9)),
                "amount_paise": _money_paise(found.group(10)),
            }
        )

    lines.sort(key=lambda row: row["line_no"])
    return {
        "supplier_name": supplier_name or "Unknown supplier",
        "supplier_gstin": supplier_gstin,
        "buyer_name": buyer_name,
        "buyer_gstin": buyer_gstin,
        "invoice_no": invoice_no,
        "invoice_date": invoice_date,
        "grand_total_paise": grand_total_paise,
        "lines": lines,
        "line_count": len(lines),
        "qty_total": sum(row["qty"] for row in lines),
    }


def parse_purchase_pdf(data: bytes) -> dict:
    text = extract_pdf_text(data)
    parsed = parse_purchase_invoice(text)
    parsed["text_chars"] = len(text.strip())
    return parsed

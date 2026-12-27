"""Public shop pages for Kailash Automobiles."""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

router = APIRouter()


def _templates():
    from ..main import templates

    return templates


def _kailash_page(request: Request, template: str, page_title: str, active_page: str, page_description: str = ""):
    context = {
        "page_title": page_title,
        "active_page": active_page,
        "shop_name": "Kailash Automobiles",
        "city_name": "Tiptur",
        "domain_name": "kailash.tipturbroadband.in",
        "phone_display": "98862 23332",
        "phone_tel": "+919886223332",
        "mobile_display": "99800 00778",
        "mobile_tel": "+919980000778",
        "address_line": "No. 63/5, SVP Compound, B H Road, Tiptur 572201",
    }
    if page_description:
        context["page_description"] = page_description
    return _templates().TemplateResponse(request, template, context)


@router.get("/")
def root():
    return RedirectResponse("/kailash/", status_code=303)


@router.get("/kailash", response_class=HTMLResponse)
@router.get("/kailash/")
def kailash_home(request: Request):
    return _kailash_page(
        request,
        "kailash_home.html",
        "Kailash Automobiles | Authorised dealer in Tiptur",
        "home",
    )


@router.get("/kailash/about", response_class=HTMLResponse)
def kailash_about(request: Request):
    return _kailash_page(
        request,
        "kailash_about.html",
        "About Us | Kailash Automobiles",
        "about",
        "About Kailash Automobiles, the Tiptur shop for genuine 4-wheeler parts and oils.",
    )


@router.get("/kailash/products", response_class=HTMLResponse)
def kailash_products(request: Request):
    return _kailash_page(
        request,
        "kailash_products.html",
        "Products | Kailash Automobiles",
        "products",
        "Spare groups and oils sold at Kailash Automobiles in Tiptur.",
    )


@router.get("/kailash/brands", response_class=HTMLResponse)
def kailash_brands(request: Request):
    return _kailash_page(
        request,
        "kailash_brands.html",
        "Brands | Kailash Automobiles",
        "brands",
        "Vehicle and oil brands handled by Kailash Automobiles in Tiptur.",
    )


@router.get("/kailash/catalogues", response_class=HTMLResponse)
def kailash_catalogues(request: Request):
    return _kailash_page(
        request,
        "kailash_catalogues.html",
        "Catalogues | Kailash Automobiles",
        "catalogues",
        "Ask Kailash Automobiles to check the brand catalogue for your vehicle and old part number.",
    )


@router.get("/kailash/contact", response_class=HTMLResponse)
def kailash_contact(request: Request):
    return _kailash_page(
        request,
        "kailash_contact.html",
        "Contact | Kailash Automobiles",
        "contact",
        "Call, WhatsApp, or visit Kailash Automobiles on B H Road, Tiptur.",
    )

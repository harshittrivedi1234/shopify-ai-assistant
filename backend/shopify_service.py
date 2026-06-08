"""
shopify_service.py – v6: GraphQL API for email lookup (works on free plan)
"""
from __future__ import annotations
import os
from typing import Optional
import httpx
from dotenv import load_dotenv

load_dotenv()

STORE_URL   = os.getenv("SHOPIFY_STORE_URL", "").rstrip("/")
API_TOKEN   = os.getenv("SHOPIFY_ADMIN_API_TOKEN", "")
API_VERSION = os.getenv("SHOPIFY_API_VERSION", "2026-04")

def _rest_headers():
    return {
        "X-Shopify-Access-Token": API_TOKEN,
        "Content-Type": "application/json",
    }

def _graphql_url():
    return f"{STORE_URL}/admin/api/{API_VERSION}/graphql.json"

def _base():
    return f"{STORE_URL}/admin/api/{API_VERSION}"

def check_config() -> Optional[str]:
    if not STORE_URL or "your-store" in STORE_URL:
        return "SHOPIFY_STORE_URL not set"
    if not API_TOKEN or "xxxx" in API_TOKEN:
        return "SHOPIFY_ADMIN_API_TOKEN not set"
    return None


# ── Customer lookup via GraphQL ───────────────────────────────────────────
async def get_customer_by_email(email: str) -> Optional[dict]:
    email = email.strip().lower()

    # GraphQL query — works on free plan
    query = """
    query getCustomerByEmail($query: String!) {
      customers(first: 5, query: $query) {
        edges {
          node {
            id
            firstName
            lastName
            defaultEmailAddress {
              emailAddress
            }
            email
          }
        }
      }
    }
    """

    payload = {
        "query": query,
        "variables": {"query": f"email:{email}"}
    }

    async with httpx.AsyncClient(timeout=20) as client:
        try:
            r = await client.post(
                _graphql_url(),
                headers=_rest_headers(),
                json=payload
            )
            if r.status_code == 401:
                raise ValueError("401 Unauthorized – SHOPIFY_ADMIN_API_TOKEN is wrong.")
            r.raise_for_status()
            data = r.json()

            edges = data.get("data", {}).get("customers", {}).get("edges", [])
            for edge in edges:
                node = edge.get("node", {})
                # Try both email fields
                stored_email = ""
                if node.get("email"):
                    stored_email = node["email"].strip().lower()
                elif node.get("defaultEmailAddress"):
                    stored_email = node["defaultEmailAddress"].get("emailAddress","").strip().lower()

                if stored_email == email:
                    # Extract numeric ID from GID
                    gid = node.get("id","")  # gid://shopify/Customer/123456
                    numeric_id = int(gid.split("/")[-1]) if gid else 0
                    return {
                        "id": numeric_id,
                        "email": stored_email,
                        "first_name": node.get("firstName",""),
                        "last_name": node.get("lastName",""),
                    }
        except ValueError:
            raise
        except Exception as e:
            # Fallback to REST if GraphQL fails
            pass

    # Fallback: REST API
    async with httpx.AsyncClient(timeout=20) as client:
        try:
            r = await client.get(
                f"{_base()}/customers/search.json",
                headers=_rest_headers(),
                params={"query": f"email:{email}", "limit": 10}
            )
            r.raise_for_status()
            for c in r.json().get("customers", []):
                stored = (c.get("email") or "").strip().lower()
                if stored == email:
                    return c
        except Exception:
            pass

    return None


# ── Orders ────────────────────────────────────────────────────────────────
async def get_orders_for_customer(customer_id: int) -> list[dict]:
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.get(
            f"{_base()}/orders.json",
            headers=_rest_headers(),
            params={"customer_id": customer_id, "status": "any", "limit": 50}
        )
        r.raise_for_status()
        return r.json().get("orders", [])


def format_orders(orders: list[dict]) -> str:
    if not orders:
        return "No orders found."
    lines = []
    for o in orders:
        items = ", ".join(
            f"{li['title']} x{li['quantity']}"
            for li in o.get("line_items", [])
        )
        status = o.get("fulfillment_status") or "unfulfilled"
        lines.append(
            f"• Order #{o['order_number']} | "
            f"{o.get('created_at','')[:10]} | "
            f"Status: {status} | "
            f"Total: {o.get('current_total_price','?')} {o.get('currency','INR')} | "
            f"Items: {items}"
        )
    return "\n".join(lines)


# ── Products ──────────────────────────────────────────────────────────────
async def get_products(limit: int = 10) -> list[dict]:
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.get(
            f"{_base()}/products.json",
            headers=_rest_headers(),
            params={"limit": limit, "published_status": "published"}
        )
        r.raise_for_status()
        return r.json().get("products", [])


def format_products(products: list[dict]) -> str:
    if not products:
        return "No products available."
    lines = []
    for p in products:
        variants = p.get("variants", [])
        price = variants[0].get("price", "?") if variants else "?"
        lines.append(f"• [{p['id']}] {p['title']} – ₹{price}")
    return "\n".join(lines)


def get_variant_id(products: list[dict], product_id: int) -> Optional[int]:
    for p in products:
        if p["id"] == product_id:
            variants = p.get("variants", [])
            if variants:
                return variants[0]["id"]
    return None


# ── Create Order ──────────────────────────────────────────────────────────
async def create_order(customer: dict, variant_id: int, quantity: int = 1) -> dict:
    payload = {
        "order": {
            "customer": {"id": customer["id"]},
            "line_items": [{"variant_id": variant_id, "quantity": quantity}],
            "financial_status": "pending",
            "send_receipt": True,
            "email": customer["email"],
        }
    }
    async with httpx.AsyncClient(timeout=25) as client:
        r = await client.post(
            f"{_base()}/orders.json",
            headers=_rest_headers(),
            json=payload
        )
        r.raise_for_status()
        return r.json().get("order", {})

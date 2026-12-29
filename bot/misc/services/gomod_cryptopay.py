import hashlib
import hmac
import json
import time
from decimal import Decimal
from urllib.parse import quote
import aiohttp
from bot.misc.payment_settings import get_payment_settings

class GoModCryptoPayError(RuntimeError):
    pass

async def create_invoice(*, amount: Decimal, external_id: str) -> dict:
    cfg = get_payment_settings()
    if not cfg["GOMOD_CRYPTOPAY_ENABLED"] == "1" or not cfg["GOMOD_CRYPTOPAY_API_KEY"]:
        raise GoModCryptoPayError("BSC USDT payment service is not configured")
    payload = {"network": "bsc", "symbol": "USDT", "amount": format(amount, "f"), "external_id": external_id}
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(cfg["GOMOD_CRYPTOPAY_URL"].rstrip("/") + "/api/v1/invoices", json=payload, headers={"X-Api-Key": cfg["GOMOD_CRYPTOPAY_API_KEY"]}) as resp:
            data = await resp.json(content_type=None)
            if resp.status >= 300:
                raise GoModCryptoPayError(f"Invoice API HTTP {resp.status}")
    invoice = data.get("data", {}).get("invoice")
    if not isinstance(invoice, dict) or not invoice.get("id") or invoice.get("network") != "bsc" or str(invoice.get("symbol", "")).upper() != "USDT":
        raise GoModCryptoPayError("Payment service returned invalid BSC USDT invoice")
    invoice["external_id"] = external_id
    if not invoice.get("pay_address") or not invoice.get("pay_amount_units") or not invoice.get("pay_amount"):
        raise GoModCryptoPayError("Payment service omitted pay address or exact pay amount")
    return invoice

def verify_webhook(secret: str, timestamp: str, signature: str, body: bytes, max_age: int = 300) -> bool:
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    if abs(int(time.time()) - ts) > max_age:
        return False
    expected = "sha256=" + hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)

def invoice_checkout_url(base_url: str, invoice_id: str) -> str:
    return base_url.rstrip("/") + "/i/" + quote(invoice_id, safe="")

async def get_invoice(invoice_id: str) -> dict:
    cfg=get_payment_settings()
    timeout=aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(cfg["GOMOD_CRYPTOPAY_URL"].rstrip("/")+"/api/v1/invoices/"+quote(invoice_id,safe=""),headers={"X-Api-Key":cfg["GOMOD_CRYPTOPAY_API_KEY"]}) as resp:
            data=await resp.json(content_type=None)
            if resp.status>=300: raise GoModCryptoPayError(f"Invoice lookup HTTP {resp.status}")
    invoice=data.get("data",{}).get("invoice")
    if not isinstance(invoice,dict): raise GoModCryptoPayError("Invoice lookup response invalid")
    return invoice


async def cancel_invoice(invoice_id: str) -> bool:
    cfg = get_payment_settings()
    timeout = aiohttp.ClientTimeout(total=10)
    url = cfg["GOMOD_CRYPTOPAY_URL"].rstrip("/") + "/api/v1/invoices/" + quote(invoice_id, safe="") + "/cancel"
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(url, headers={"X-Api-Key": cfg["GOMOD_CRYPTOPAY_API_KEY"]}) as resp:
            await resp.read()
            return resp.status < 300

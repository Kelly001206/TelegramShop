from bot.misc.payment_settings import get_payment_settings
import aiohttp
import json
import math
import hashlib
from urllib.parse import urlencode
from typing import Optional
from decimal import Decimal

from aiogram import Bot
from aiogram.types import LabeledPrice

from bot.misc import EnvKeys
from bot.i18n import localize

# Currencies without minor units (no cents)
ZERO_DEC_CURRENCIES = {"JPY", "KRW"}


def currency_to_stars(amount_rub: int) -> int:
    """
    Convert currency amount to integer number of Telegram Stars.
    round up (ceil) to avoid undercharging.
    """
    return int(math.ceil(float(amount_rub) * EnvKeys.STARS_PER_VALUE))


async def send_stars_invoice(
        bot: Bot,
        chat_id: int,
        amount: int,
        title: Optional[str] = None,
        description: Optional[str] = None,
        payload_extra: Optional[dict] = None,
):
    """
    Send Telegram Stars invoice (currency='XTR', provider_token='').
    LabeledPrice.amount for Stars is a whole number of stars.
    """
    stars = currency_to_stars(amount)

    prices = [LabeledPrice(label=localize("payments.invoice.label.stars", stars=stars), amount=stars)]
    payload = {
        "op": "topup_balance_stars",
        "amount_rub": int(amount),
        "stars": stars,
    }
    if payload_extra:
        payload.update(payload_extra)

    await bot.send_invoice(
        chat_id=chat_id,
        title=title or localize("payments.invoice.title.topup"),
        description=description or localize("payments.invoice.desc.topup.stars", amount=int(amount), currency=EnvKeys.PAY_CURRENCY),
        payload=json.dumps(payload),
        provider_token="",
        currency="XTR",
        prices=prices,
    )


def _minor_units_for(currency: str) -> int:
    """
    Return multiplier to convert major units to minor units.
    """
    return 1 if currency.upper() in ZERO_DEC_CURRENCIES else 100


def payload_amount(payload: dict) -> int:
    """Read the requested top-up amount (major units) out of an invoice payload.

    Returns 0 when the payload carries no usable amount.
    """
    for key in ("amount", "amount_rub"):
        if key in payload:
            try:
                return int(payload[key])
            except (TypeError, ValueError):
                return 0
    return 0


async def send_fiat_invoice(
        *,
        bot: Bot,
        chat_id: int,
        amount: int,
        title: Optional[str] = None,
        description: Optional[str] = None,
):
    """
    Send invoice via Telegram Payments (fiat provider).
    `amount` is given in major units (e.g., RUB, USD).
    """
    provider_token = EnvKeys.TELEGRAM_PROVIDER_TOKEN
    if not provider_token:
        raise RuntimeError("TELEGRAM_PROVIDER_TOKEN is not set")

    currency = (getattr(EnvKeys, "PAY_CURRENCY", None) or "RUB").upper()
    multiplier = _minor_units_for(currency)
    amount_minor = int(amount) * multiplier

    prices = [
        LabeledPrice(
            label=localize("payments.invoice.label.fiat", amount=int(amount), currency=currency),
            amount=amount_minor,
        )
    ]
    payload = json.dumps({"type": "balance_topup", "amount": int(amount)})

    await bot.send_invoice(
        chat_id=chat_id,
        title=title or localize("payments.invoice.title.topup"),
        description=description or localize("payments.invoice.desc.topup.fiat"),
        payload=payload,
        provider_token=provider_token,
        currency=currency,
        prices=prices,
        request_timeout=60,
    )


class CryptoPayAPIError(Exception):
    """Exception raised when CryptoPay API returns an error."""

    def __init__(self, code: int, name: str, message: str = None):
        self.code = code
        self.name = name
        self.message = message or name
        super().__init__(f"CryptoPay API Error [{code}]: {name}")


class CircuitBreaker:
    """Simple circuit breaker for external API calls."""

    def __init__(self, failure_threshold: int = 5, recovery_timeout: int = 60):
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self._failure_count = 0
        self._last_failure_time: float = 0
        self._state = "closed"  # closed, open

    @property
    def is_open(self) -> bool:
        if self._state == "open":
            import time
            if time.time() - self._last_failure_time > self.recovery_timeout:
                self._state = "closed"
                self._failure_count = 0
                return False
            return True
        return False

    def record_success(self):
        self._failure_count = 0
        self._state = "closed"

    def record_failure(self):
        import time
        self._failure_count += 1
        self._last_failure_time = time.time()
        if self._failure_count >= self.failure_threshold:
            self._state = "open"


# Shared circuit breaker instance for CryptoPay API
_crypto_circuit_breaker = CircuitBreaker(failure_threshold=5, recovery_timeout=60)


class CryptoPayAPI:
    """
    Minimal async client for Crypto Bot API used to create and fetch invoices.
    """

    _timeout = aiohttp.ClientTimeout(total=30)
    _session: Optional[aiohttp.ClientSession] = None

    def __init__(self):
        self.token = get_payment_settings()["CRYPTO_PAY_TOKEN"]
        self.base_url = "https://pay.crypt.bot/api"
        self.circuit_breaker = _crypto_circuit_breaker

    @classmethod
    def _get_session(cls) -> aiohttp.ClientSession:
        if cls._session is None or cls._session.closed:
            cls._session = aiohttp.ClientSession(timeout=cls._timeout)
        return cls._session

    @classmethod
    async def close_session(cls):
        if cls._session and not cls._session.closed:
            await cls._session.close()
            cls._session = None

    async def _request(self, method: str, params: dict) -> dict:
        if self.circuit_breaker.is_open:
            raise CryptoPayAPIError(
                code=503,
                name="SERVICE_UNAVAILABLE",
                message="CryptoPay API temporarily unavailable, please try again later"
            )

        headers = {"Crypto-Pay-API-Token": self.token}
        url = f"{self.base_url}/{method}"
        session = self._get_session()

        try:
            if method.startswith("get"):
                async with session.get(url, params=params, headers=headers) as resp:
                    resp.raise_for_status()
                    data = await resp.json()
            else:
                async with session.post(url, json=params, headers=headers) as resp:
                    resp.raise_for_status()
                    data = await resp.json()
        except CryptoPayAPIError:
            raise
        except Exception:
            self.circuit_breaker.record_failure()
            raise

        # Check for API-level errors (HTTP 200 but ok=false)
        if not data.get("ok", False):
            error = data.get("error", {})
            raise CryptoPayAPIError(
                code=error.get("code", 0),
                name=error.get("name", "UNKNOWN_ERROR")
            )

        self.circuit_breaker.record_success()
        return data

    async def create_invoice(
            self,
            amount: float,
            expires_in: int,
            currency: str = getattr(EnvKeys, "PAY_CURRENCY", None) or "RUB",
            accepted_assets: str = "TON,USDT",
            payload: Optional[str] = None,
            description: Optional[str] = None,
            hidden_message: Optional[str] = None,
    ) -> dict:
        """
        Create a Crypto Pay invoice for given fiat amount/currency.
        """
        params = {
            "currency_type": "fiat",
            "fiat": currency,
            "amount": str(amount),
            "accepted_assets": accepted_assets,
            "expires_in": expires_in,
        }
        if payload:
            params["payload"] = payload
        if description:
            params["description"] = description
        if hidden_message:
            params["hidden_message"] = hidden_message

        response = await self._request("createInvoice", params)
        return response.get("result") or {}

    async def get_invoice(self, invoice_id: str) -> dict:
        """
        Fetch a single invoice by id.
        """
        params = {"invoice_ids": invoice_id}
        res = await self._request("getInvoices", params)
        items = res.get("result", {}).get("items")
        return items[0] if items else {}


class EasyPayAPI:
    """EasyPay (易支付-compatible) signed payment URL client."""
    @staticmethod
    def sign(params: dict, key: str) -> str:
        raw = "&".join(f"{k}={params[k]}" for k in sorted(params) if params[k] not in (None, ""))
        return hashlib.md5((raw + key).encode("utf-8")).hexdigest()

    @classmethod
    def build_url(cls, *, amount: Decimal, order_id: str, notify_url: str, return_url: str) -> str:
        if not (get_payment_settings()["EASYPAY_GATEWAY"] and get_payment_settings()["EASYPAY_PID"] and get_payment_settings()["EASYPAY_KEY"]):
            raise RuntimeError("EASYPAY_GATEWAY, EASYPAY_PID and EASYPAY_KEY are required")
        params = {
            "pid": get_payment_settings()["EASYPAY_PID"], "type": "alipay",
            "out_trade_no": order_id, "notify_url": notify_url,
            "return_url": return_url, "name": "账户余额充值",
            "money": f"{Decimal(str(amount)):.2f}",
        }
        params["sign"] = cls.sign(params, get_payment_settings()["EASYPAY_KEY"])
        params["sign_type"] = "MD5"
        return get_payment_settings()["EASYPAY_GATEWAY"].rstrip("/") + "/submit.php?" + urlencode(params)


async def get_binance_usdt_cny_rate(*, force_refresh: bool = False) -> Decimal:
    """Cache Binance P2P USDT/CNY sell quote for at most one day."""
    from datetime import datetime, timezone
    from decimal import InvalidOperation
    from bot.misc.payment_settings import get_payment_settings, save_payment_settings
    settings = get_payment_settings()
    now = datetime.now(timezone.utc)
    try:
        updated = datetime.fromisoformat(settings.get("EASYPAY_RATE_UPDATED_AT", "").replace("Z", "+00:00"))
        cached = Decimal(settings.get("EASYPAY_CNY_PER_USDT", "0"))
    except (ValueError, InvalidOperation):
        updated, cached = None, Decimal("0")
    if not force_refresh and updated and cached > 0 and (now - updated).total_seconds() < 86400:
        return cached
    url = "https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search"
    payload = {"asset":"USDT","fiat":"CNY","tradeType":"SELL","page":1,"rows":5,"payTypes":[],"publisherType":None}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session:
            async with session.post(url, json=payload, headers={"Content-Type":"application/json","User-Agent":"Mozilla/5.0"}) as response:
                if response.status != 200:
                    raise RuntimeError(f"Binance P2P HTTP {response.status}")
                result = await response.json()
        prices = [Decimal(str(item["adv"]["price"])) for item in result.get("data",[]) if item.get("adv",{}).get("price")]
        if not prices:
            raise RuntimeError("Binance P2P returned no USDT/CNY sell quotes")
        # Median of the first five offers reduces a single outlier's effect.
        prices.sort()
        rate = prices[len(prices)//2].quantize(Decimal("0.0001"))
        if rate <= 0:
            raise RuntimeError("Binance returned invalid USDT/CNY rate")
        settings["EASYPAY_CNY_PER_USDT"] = format(rate, "f")
        settings["EASYPAY_RATE_UPDATED_AT"] = now.isoformat()
        save_payment_settings(settings)
        return rate
    except Exception:
        if cached > 0:
            return cached
        raise

import hmac
import hashlib
import logging
import json
import os
import time
from decimal import Decimal, InvalidOperation
from typing import Any

from sqladmin import Admin, ModelView
from sqladmin.authentication import AuthenticationBackend
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse, HTMLResponse
from starlette.middleware.sessions import SessionMiddleware
from starlette.routing import Route
from sqlalchemy import text, select, func

from markupsafe import Markup, escape
from wtforms import SelectField
from wtforms.validators import Optional as WtfOptional
from sqlalchemy import select as sa_select

from bot.misc import EnvKeys
from bot.misc.payment_settings import get_payment_settings, save_payment_settings
from bot.database.methods.audit import log_audit

logger = logging.getLogger(__name__)


def _client_ip(request: Request) -> str:
    """Resolve the real client IP, trusting X-Forwarded-For only from loopback.

    When a reverse proxy on the same host fronts the panel, request.client.host
    is 127.0.0.1; the original client is then the first hop of X-Forwarded-For.
    That header ONLY when the socket peer is loopback, so an external
    client cannot spoof its IP (which would otherwise defeat the default-cred
    guard and the login rate limiter).
    """
    peer = request.client.host if request.client else ""
    if peer in ("127.0.0.1", "::1"):
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return peer


class LoginRateLimiter:
    """In-memory rate limiter for login attempts by IP."""

    def __init__(self, max_attempts: int = 5, lockout_seconds: int = 900):
        self.max_attempts = max_attempts
        self.lockout_seconds = lockout_seconds
        self._attempts: dict[str, list[float]] = {}
        self._last_cleanup: float = time.time()

    def is_blocked(self, ip: str) -> bool:
        if ip not in self._attempts:
            return False
        now = time.time()
        self._attempts[ip] = [t for t in self._attempts[ip] if now - t < self.lockout_seconds]
        return len(self._attempts[ip]) >= self.max_attempts

    def record_failure(self, ip: str) -> None:
        now = time.time()
        if now - self._last_cleanup > 600:
            self._attempts = {
                k: [t for t in v if now - t < self.lockout_seconds]
                for k, v in self._attempts.items()
                if any(now - t < self.lockout_seconds for t in v)
            }
            self._last_cleanup = now
        if ip not in self._attempts:
            self._attempts[ip] = []
        self._attempts[ip].append(now)

    def reset(self, ip: str) -> None:
        self._attempts.pop(ip, None)


_login_limiter = LoginRateLimiter()
from bot.database.main import Database
from bot.database.models.main import (
    User, Role, Categories, Goods, ItemValues,
    BoughtGoods, Operations, Payments, ReferralEarnings,
    AuditLog, PromoCodes, CartItems, Reviews, promo_scope_for,
)
from bot.misc.metrics import get_metrics
from bot.misc.caching import get_cache_manager
from bot.database.methods.read import (
    invalidate_user_cache, invalidate_item_cache, invalidate_rating_cache, get_item_name_by_id,
)
from bot.database.methods.cache_utils import safe_create_task
from bot.misc.services.restock_notifier import notify_restock
from bot.middleware.security import invalidate_auth_caches, flush_all_role_caches


# Authentication
class AdminAuth(AuthenticationBackend):
    async def login(self, request: Request) -> bool:
        ip = _client_ip(request)

        if _login_limiter.is_blocked(ip):
            await log_audit("web_login_blocked", level="WARNING", details=f"ip={ip}", ip_address=ip)
            return False

        form = await request.form()
        username = form.get("username")
        password = form.get("password")

        # Constant-time comparison to avoid leaking credential length/content via
        # response timing. str() guards against a missing form field (None).
        creds_ok = (
            hmac.compare_digest(str(username), str(EnvKeys.ADMIN_USERNAME))
            and hmac.compare_digest(str(password), str(EnvKeys.ADMIN_PASSWORD))
        )
        if creds_ok:
            if (
                username == "admin" and password == "admin"
                and ip not in ("127.0.0.1", "::1", "localhost")
            ):
                await log_audit("web_login_blocked_default_creds", level="WARNING", details=f"ip={ip}", ip_address=ip)
                return False
            request.session.update({"authenticated": True})
            _login_limiter.reset(ip)
            await log_audit("web_login", user_id=None, details=f"user={username}", ip_address=ip)
            return True

        _login_limiter.record_failure(ip)
        await log_audit("web_login_failed", level="WARNING", details=f"user={username}", ip_address=ip)
        return False

    async def logout(self, request: Request) -> bool:
        await log_audit("web_logout", ip_address=_client_ip(request))
        request.session.clear()
        return True

    async def authenticate(self, request: Request) -> bool:
        return request.session.get("authenticated", False)


def _safe_model_repr(model: Any, max_len: int = 500) -> str:
    """Return a truncated repr that excludes sensitive fields."""
    _sensitive = {"balance", "password", "secret", "token", "value"}
    parts = []
    for col in getattr(model, "__table__", None).columns if hasattr(model, "__table__") else ():
        if col.name in _sensitive:
            continue
        val = getattr(model, col.name, None)
        parts.append(f"{col.name}={val!r}")
    result = f"{type(model).__name__}({', '.join(parts)})"
    return result[:max_len]


_notifier_bot: Any = None


def set_notifier_bot(bot: Any) -> None:
    global _notifier_bot
    _notifier_bot = bot


# Audited base view for mutable models
class AuditModelView(ModelView):
    async def after_model_change(self, data: dict, model: Any, is_created: bool, request: Request) -> None:
        action = f"sqladmin_{'create' if is_created else 'update'}"
        await log_audit(
            action,
            resource_type=self.name,
            resource_id=str(getattr(model, 'id', getattr(model, 'name', None))),
            details=_safe_model_repr(model),
            ip_address=_client_ip(request),
        )

    async def after_model_delete(self, model: Any, request: Request) -> None:
        await log_audit(
            "sqladmin_delete",
            resource_type=self.name,
            resource_id=str(getattr(model, 'id', getattr(model, 'name', None))),
            details=_safe_model_repr(model),
            ip_address=_client_ip(request),
        )


# Model Views
class UserAdmin(AuditModelView, model=User):
    column_list = [User.telegram_id, User.balance, User.role_id, User.referral_id,
                   User.registration_date, User.is_blocked]
    column_searchable_list = [User.telegram_id]
    column_sortable_list = [User.telegram_id, User.balance, User.registration_date]
    column_default_sort = (User.registration_date, True)
    form_excluded_columns = [
        User.user_operations, User.user_goods,
        User.referral_earnings_received, User.referral_earnings_generated,
    ]
    name = "User"
    name_plural = "Users"
    icon = "fa-solid fa-users"

    async def _invalidate(self, model: Any, *, blocked: bool | None = None) -> None:
        # A web edit of balance/role_id/is_blocked would otherwise be served stale
        # from Redis (user/role, up to 600s) and from the middleware's in-memory
        # role cache + blocked set (until restart). Clear both; the blocked set
        # is authoritative per-update, so pass the new block state explicitly.
        tid = getattr(model, "telegram_id", None)
        if tid is not None:
            safe_create_task(invalidate_user_cache(int(tid)))
            invalidate_auth_caches(int(tid), blocked=blocked)

    async def after_model_change(self, data: dict, model: Any, is_created: bool, request: Request) -> None:
        await super().after_model_change(data, model, is_created, request)
        await self._invalidate(model, blocked=bool(getattr(model, "is_blocked", False)))

    async def after_model_delete(self, model: Any, request: Request) -> None:
        await super().after_model_delete(model, request)
        await self._invalidate(model, blocked=False)


_PERM_FLAGS = [
    (1,   "USE"),
    (2,   "BROADCAST"),
    (4,   "SETTINGS"),
    (8,   "USERS"),
    (16,  "CATALOG"),
    (32,  "ADMINS"),
    (64,  "OWNER"),
    (128, "STATS"),
    (256, "BALANCE"),
    (512, "PROMOS"),
]


def _format_perms_html(model, name):
    perms = getattr(model, name, 0) or 0
    if not perms:
        return Markup('<span style="color:#999">\u2014</span>')
    badges = []
    for bit, label in _PERM_FLAGS:
        if perms & bit:
            badges.append(
                f'<span style="display:inline-block;background:#e2e8f0;padding:1px 6px;'
                f'border-radius:4px;margin:1px;font-size:12px">{label}</span>'
            )
    raw = f'<span style="color:#999;font-size:11px;margin-left:4px">({perms})</span>'
    return Markup(" ".join(badges) + raw)


class RoleAdmin(AuditModelView, model=Role):
    column_list = [Role.id, Role.name, Role.default, Role.permissions]
    column_details_exclude_list = ["users"]
    form_excluded_columns = [Role.users]
    column_sortable_list = [Role.id, Role.name]
    name = "Role"
    name_plural = "Roles"
    icon = "fa-solid fa-shield-halved"
    column_formatters = {"permissions": _format_perms_html}
    column_formatters_detail = {"permissions": _format_perms_html}
    form_args = {
        "permissions": {
            "description": (
                "Bitmask value — sum the flags you need: "
                "USE=1, BROADCAST=2, SETTINGS=4, USERS=8, CATALOG=16, ADMINS=32, "
                "OWNER=64, STATS=128, BALANCE=256, PROMOS=512. "
                "Example: 927 = full Admin, 1023 = all (Owner)."
            ),
        },
    }

    @staticmethod
    async def _flush_role_caches() -> None:
        # A Role's permission bitmask affects every user holding that role, so
        # invalidation cannot be scoped to one id: flush all role caches.
        await flush_all_role_caches()

    async def after_model_change(self, data: dict, model: Any, is_created: bool, request: Request) -> None:
        await super().after_model_change(data, model, is_created, request)
        await self._flush_role_caches()

    async def after_model_delete(self, model: Any, request: Request) -> None:
        await super().after_model_delete(model, request)
        await self._flush_role_caches()


class CategoryAdmin(AuditModelView, model=Categories):
    column_list = [Categories.name]
    column_searchable_list = [Categories.name]
    form_excluded_columns = [Categories.items]
    name = "Category"
    name_plural = "Categories"
    icon = "fa-solid fa-folder"


class GoodsAdmin(AuditModelView, model=Goods):
    column_list = [Goods.id, Goods.name, Goods.price, Goods.sale_percent,
                   Goods.sale_until, Goods.description, Goods.category_id]
    column_searchable_list = [Goods.name]
    column_sortable_list = [Goods.id, Goods.name, Goods.price]
    form_excluded_columns = [Goods.values]
    name = "Product"
    name_plural = "Products"
    icon = "fa-solid fa-box"
    form_args = {
        "sale_percent": {
            "description": (
                "Discount percent (0-100) applied while the sale is active. "
                "Leave empty to disable the sale."
            ),
        },
        "sale_until": {
            "description": (
                "Sale end time (UTC). The discount applies only while this is in "
                "the future; a past/empty value means no active sale."
            ),
        },
    }

    async def _invalidate(self, model: Any) -> None:
        name = getattr(model, "name", None)
        if name:
            safe_create_task(invalidate_item_cache(name))

    async def after_model_change(self, data: dict, model: Any, is_created: bool, request: Request) -> None:
        await super().after_model_change(data, model, is_created, request)
        await self._invalidate(model)

    async def after_model_delete(self, model: Any, request: Request) -> None:
        await super().after_model_delete(model, request)
        await self._invalidate(model)


class ItemValuesAdmin(AuditModelView, model=ItemValues):
    column_list = [ItemValues.id, ItemValues.item_id, ItemValues.value, ItemValues.is_infinity]
    column_searchable_list = [ItemValues.value]
    column_sortable_list = [ItemValues.id, ItemValues.item_id]
    name = "Stock Item"
    name_plural = "Stock Items"
    icon = "fa-solid fa-warehouse"
    list_template = "item_values_list.html"

    async def _item_name(self, model: Any) -> str | None:
        item_id = getattr(model, "item_id", None)
        return await get_item_name_by_id(int(item_id)) if item_id is not None else None

    async def _invalidate(self, name: str) -> None:
        safe_create_task(invalidate_item_cache(name))

    async def after_model_change(self, data: dict, model: Any, is_created: bool, request: Request) -> None:
        await super().after_model_change(data, model, is_created, request)
        name = await self._item_name(model)
        if not name:
            return
        await self._invalidate(name)

        if is_created and _notifier_bot is not None:
            safe_create_task(notify_restock(_notifier_bot, name))

    async def after_model_delete(self, model: Any, request: Request) -> None:
        await super().after_model_delete(model, request)
        name = await self._item_name(model)
        if name:
            await self._invalidate(name)


class BoughtGoodsAdmin(ModelView, model=BoughtGoods):
    column_list = [BoughtGoods.id, BoughtGoods.item_name, BoughtGoods.value,
                   BoughtGoods.price, BoughtGoods.buyer_id, BoughtGoods.bought_datetime,
                   BoughtGoods.unique_id]
    column_searchable_list = [BoughtGoods.item_name, BoughtGoods.buyer_id, BoughtGoods.unique_id]
    column_sortable_list = [BoughtGoods.id, BoughtGoods.bought_datetime, BoughtGoods.price]
    column_default_sort = (BoughtGoods.id, True)
    can_create = False
    can_edit = False
    can_delete = False
    name = "Purchase"
    name_plural = "Purchases"
    icon = "fa-solid fa-cart-shopping"


class OperationsAdmin(ModelView, model=Operations):
    column_list = [Operations.id, Operations.user_id, Operations.operation_value,
                   Operations.operation_time]
    column_searchable_list = [Operations.user_id]
    column_sortable_list = [Operations.id, Operations.operation_time, Operations.operation_value]
    column_default_sort = (Operations.id, True)
    can_create = False
    can_edit = False
    can_delete = False
    name = "Operation"
    name_plural = "Operations"
    icon = "fa-solid fa-money-bill-transfer"


class PaymentsAdmin(ModelView, model=Payments):
    column_list = [Payments.id, Payments.provider, Payments.external_id, Payments.user_id,
                   Payments.amount, Payments.currency, Payments.status, Payments.created_at]
    column_searchable_list = [Payments.user_id, Payments.external_id, Payments.provider]
    column_sortable_list = [Payments.id, Payments.created_at, Payments.amount, Payments.status]
    column_default_sort = (Payments.id, True)
    can_create = False
    can_edit = False
    can_delete = False
    name = "Payment"
    name_plural = "Payments"
    icon = "fa-solid fa-credit-card"


class ReferralEarningsAdmin(ModelView, model=ReferralEarnings):
    column_list = [ReferralEarnings.id, ReferralEarnings.referrer_id,
                   ReferralEarnings.referral_id, ReferralEarnings.amount,
                   ReferralEarnings.original_amount, ReferralEarnings.created_at]
    column_searchable_list = [ReferralEarnings.referrer_id, ReferralEarnings.referral_id]
    column_sortable_list = [ReferralEarnings.id, ReferralEarnings.created_at, ReferralEarnings.amount]
    column_default_sort = (ReferralEarnings.id, True)
    can_create = False
    can_edit = False
    can_delete = False
    name = "Referral Earning"
    name_plural = "Referral Earnings"
    icon = "fa-solid fa-handshake"


class AuditLogAdmin(ModelView, model=AuditLog):
    column_list = [AuditLog.id, AuditLog.timestamp, AuditLog.level, AuditLog.user_id,
                   AuditLog.action, AuditLog.resource_type, AuditLog.resource_id,
                   AuditLog.details, AuditLog.ip_address]
    column_searchable_list = [AuditLog.action, AuditLog.resource_type, AuditLog.details]
    column_sortable_list = [AuditLog.id, AuditLog.timestamp, AuditLog.level, AuditLog.action]
    column_default_sort = (AuditLog.id, True)
    can_create = False
    can_edit = False
    can_delete = False
    name = "Audit Log"
    name_plural = "Audit Logs"
    icon = "fa-solid fa-clipboard-list"


def _format_promo_scope_html(model, name):
    """Render scope, flagging a promo whose bound category/item was deleted.
    """
    scope = getattr(model, name, None) or "global"
    dangling = (
        (scope == "category" and getattr(model, "category_id", None) is None)
        or (scope == "item" and getattr(model, "item_id", None) is None)
    )
    if not dangling:
        return Markup(
            f'<span style="display:inline-block;background:#e2e8f0;padding:1px 6px;'
            f'border-radius:4px;font-size:11px">{escape(scope)}</span>'
        )
    return Markup(
        f'<span style="display:inline-block;background:#e2e8f0;padding:1px 6px;'
        f'border-radius:4px;font-size:11px">{escape(scope)}</span> '
        f'<span style="display:inline-block;background:#fed7d7;color:#9b2c2c;'
        f'padding:1px 6px;border-radius:4px;font-size:11px;font-weight:600" '
        f'title="The bound category/item was deleted. This promo now applies to nothing.">'
        f'DANGLING</span>'
    )


class PromoCodeAdmin(AuditModelView, model=PromoCodes):
    column_list = [PromoCodes.id, PromoCodes.code, PromoCodes.discount_type,
                   PromoCodes.discount_value, PromoCodes.scope, PromoCodes.category_id,
                   PromoCodes.item_id, PromoCodes.max_uses, PromoCodes.current_uses,
                   PromoCodes.is_active, PromoCodes.expires_at, PromoCodes.created_at]
    column_searchable_list = [PromoCodes.code]
    column_sortable_list = [PromoCodes.id, PromoCodes.code, PromoCodes.created_at]
    column_default_sort = (PromoCodes.id, True)
    form_columns = [PromoCodes.code, PromoCodes.discount_type, PromoCodes.discount_value,
                    PromoCodes.scope, PromoCodes.max_uses, PromoCodes.expires_at, PromoCodes.is_active]
    form_overrides = {"discount_type": SelectField, "scope": SelectField}
    form_args = {
        "discount_type": {
            "choices": [
                ("percent", "Percent (% off the price)"),
                ("fixed", "Fixed amount off the price"),
                ("balance", "Balance top-up (credit the user)"),
            ],
            "description": "How discount_value is applied.",
        },
        "scope": {
            "choices": [
                ("global", "Global (whole shop)"),
                ("category", "Category (pick one in the Category field)"),
                ("item", "Item (pick one in the Item field)"),
            ],
            "description": (
                "Where the promo applies. Must match the binding: 'category' "
                "needs a Category selected, 'item' needs an Item selected, "
                "'global' needs neither. This is what keeps a promo scoped after "
                "its category/item is deleted."
            ),
        },
    }
    column_formatters = {"scope": _format_promo_scope_html}
    column_formatters_detail = {"scope": _format_promo_scope_html}
    name = "Promo Code"
    name_plural = "Promo Codes"
    icon = "fa-solid fa-tag"

    async def scaffold_form(self, *args, **kwargs):
        """Add Category / Item as dropdowns of real records."""
        Form = await super().scaffold_form(*args, **kwargs)

        async with self.session_maker() as s:
            cats = (await s.execute(
                sa_select(Categories.id, Categories.name).order_by(Categories.name)
            )).all()
            items = (await s.execute(
                sa_select(Goods.id, Goods.name).order_by(Goods.name)
            )).all()

        none_label = "— none (global) —"
        cat_choices = [("", none_label)] + [(str(cid), name) for cid, name in cats]
        item_choices = [("", none_label)] + [(str(gid), name) for gid, name in items]

        def _coerce(v):
            return int(v) if v not in (None, "", "None") else None

        class PromoFormWithBindings(Form):
            category_id = SelectField(
                "Category", choices=cat_choices, coerce=_coerce,
                validators=[WtfOptional()],
                description="Only for scope = category.",
            )
            item_id = SelectField(
                "Item", choices=item_choices, coerce=_coerce,
                validators=[WtfOptional()],
                description="Only for scope = item.",
            )

        return PromoFormWithBindings

    async def on_model_change(self, data: dict, model: Any, is_created: bool, request: Request) -> None:
        """Validate/normalize a promo before persisting."""
        code = (data.get("code") or "").strip().upper()
        if not code:
            raise ValueError("Code is required.")
        data["code"] = code

        dtype = data.get("discount_type")
        if dtype not in ("percent", "fixed", "balance"):
            raise ValueError("discount_type must be one of: percent, fixed, balance.")

        try:
            dval = Decimal(str(data.get("discount_value")))
        except (InvalidOperation, TypeError):
            raise ValueError("discount_value must be a number.")
        if dval < 0:
            raise ValueError("discount_value must be >= 0.")
        if dtype == "percent" and dval > 100:
            raise ValueError("A percent discount_value must be between 0 and 100.")

        # The SelectFields coerce to int or None; normalize anything else too.
        def _as_id(v):
            if v in (None, "", "None"):
                return None
            try:
                return int(v)
            except (TypeError, ValueError):
                return None

        category_id = _as_id(data.get("category_id"))
        item_id = _as_id(data.get("item_id"))
        data["category_id"] = category_id
        data["item_id"] = item_id

        if category_id is not None and item_id is not None:
            raise ValueError("A promo cannot bind both a category and an item — choose one.")

        scope = (data.get("scope") or "global").strip()
        expected = promo_scope_for(category_id, item_id)
        if scope != expected:
            raise ValueError(
                f"Scope '{scope}' does not match the binding — select '{expected}' "
                f"(or set/clear the matching Category/Item)."
            )


class CartItemsAdmin(ModelView, model=CartItems):
    column_list = [CartItems.id, CartItems.user_id, CartItems.item_id, CartItems.added_at]
    column_searchable_list = [CartItems.user_id, CartItems.item_id]
    column_sortable_list = [CartItems.id, CartItems.added_at]
    column_default_sort = (CartItems.id, True)
    can_create = False
    can_edit = False
    can_delete = False
    name = "Cart Item"
    name_plural = "Cart Items"
    icon = "fa-solid fa-cart-plus"



class ReviewsAdmin(AuditModelView, model=Reviews):
    column_list = [Reviews.id, Reviews.user_id, Reviews.item_id,
                   Reviews.rating, Reviews.text, Reviews.created_at]
    column_searchable_list = [Reviews.user_id, Reviews.item_id]
    column_sortable_list = [Reviews.id, Reviews.rating, Reviews.created_at]
    column_default_sort = (Reviews.id, True)
    name = "Review"
    name_plural = "Reviews"
    icon = "fa-solid fa-star"

    async def _invalidate(self, model: Any) -> None:
        # avg_rating is cached for 600s and keyed by product name, so editing a rating here would otherwise not show up in the bot until it expires.
        item_id = getattr(model, "item_id", None)
        if item_id is None:
            return
        name = await get_item_name_by_id(int(item_id))
        if name:
            safe_create_task(invalidate_rating_cache(name))

    async def after_model_change(self, data: dict, model: Any, is_created: bool, request: Request) -> None:
        await super().after_model_change(data, model, is_created, request)
        await self._invalidate(model)

    async def after_model_delete(self, model: Any, request: Request) -> None:
        await super().after_model_delete(model, request)
        await self._invalidate(model)


async def import_stock_web(request: Request) -> HTMLResponse:
    """Import one stock value per row from XLSX/CSV/TXT in the web admin."""
    if not request.session.get("authenticated"):
        return HTMLResponse("Unauthorized", status_code=401)
    form = await request.form()
    try:
        item_id = int(str(form.get("item_id") or "0"))
    except ValueError:
        return HTMLResponse("商品 ID 无效", status_code=400)
    upload = form.get("stock_file")
    if not upload or not getattr(upload, "filename", ""):
        return HTMLResponse("请选择库存文件", status_code=400)
    filename = upload.filename.lower()
    payload = await upload.read()
    import io, csv
    from bot.handlers.admin._common import parse_stock_rows
    if filename.endswith(".xlsx"):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(payload), read_only=True, data_only=True)
        rows = []
        for sheet in wb.worksheets:
            rows.extend([list(row) for row in sheet.iter_rows(values_only=True)])
        values = parse_stock_rows(rows)
    elif filename.endswith(".csv"):
        values = parse_stock_rows(list(csv.reader(io.StringIO(payload.decode("utf-8-sig", "replace")))) )
    elif filename.endswith(".txt"):
        values = parse_stock_rows([[line] for line in payload.decode("utf-8-sig", "replace").splitlines()])
    else:
        return HTMLResponse("仅支持 .xlsx、.csv、.txt", status_code=400)
    from bot.database.methods.create import add_values_bulk
    async with Database().session() as s:
        exists = await s.execute(select(Goods.id).where(Goods.id == item_id))
        if exists.scalar() is None:
            return HTMLResponse("商品 ID 不存在", status_code=404)
        item_name = (await s.execute(select(Goods.name).where(Goods.id == item_id))).scalar_one()
    added, db_dup, batch_dup, invalid = await add_values_bulk(item_name, values, is_infinity=False)
    safe_create_task(invalidate_item_cache(item_name))
    return RedirectResponse(url=f"/admin/item-values/list?msg=导入完成：读取 {len(values)} 条，新增 {added} 条，重复 {db_dup + batch_dup} 条", status_code=303)


async def easypay_notify(request: Request) -> PlainTextResponse:
    """Verify RMB payment and convert the received CNY to USDT balance."""
    # ZPAY sends asynchronous notifications as GET (POST is accepted too).
    if request.method == "GET":
        data = {str(k): str(v) for k, v in request.query_params.items()}
    else:
        form = await request.form()
        data = {str(k): str(v) for k, v in form.items()}
    logger.info("easypay callback received order=%s status=%s fields=%s", data.get("out_trade_no", ""), data.get("trade_status", ""), sorted(data.keys()))
    sign = data.pop("sign", "")
    data.pop("sign_type", None)
    settings = get_payment_settings()
    from bot.misc.services.payment import EasyPayAPI
    if not settings.get("EASYPAY_KEY") or not hmac.compare_digest(EasyPayAPI.sign(data, settings["EASYPAY_KEY"]), sign):
        logger.error("easypay callback signature rejected order=%s", data.get("out_trade_no", ""))
        return PlainTextResponse("invalid sign", status_code=400)
    if data.get("trade_status") not in ("TRADE_SUCCESS", "success"):
        return PlainTextResponse("success")
    order_id = data.get("out_trade_no", "")
    try:
        paid_cny = Decimal(data.get("money", "0")).quantize(Decimal("0.01"))
        rate = Decimal(settings.get("EASYPAY_CNY_PER_USDT", "7.20"))
    except (InvalidOperation, ValueError):
        return PlainTextResponse("invalid amount/rate", status_code=400)
    if paid_cny <= 0 or rate <= 0 or not order_id:
        return PlainTextResponse("invalid amount/order", status_code=400)
    async with Database().session() as db:
        payment = (await db.execute(sa_select(Payments).where(Payments.provider == "easypay", Payments.external_id == order_id).with_for_update())).scalars().first()
        if not payment:
            return PlainTextResponse("unknown order", status_code=404)
        if payment.status == "succeeded":
            return PlainTextResponse("success")
        if payment.currency != "CNY" or Decimal(str(payment.amount)).quantize(Decimal("0.01")) != paid_cny:
            logger.error("easypay callback amount mismatch order=%s stored=%s %s callback=%s CNY", order_id, payment.amount, payment.currency, paid_cny)
            return PlainTextResponse("payment amount mismatch", status_code=400)
        credit_usdt = (paid_cny / rate).quantize(Decimal("0.01"))
        if credit_usdt <= 0:
            return PlainTextResponse("converted amount invalid", status_code=400)
        # process_payment_with_referral consumes the pending row amount as balance credit.
        payment.amount = credit_usdt
        payment.currency = "USDT"
        await db.commit()
        user_id = payment.user_id
    from bot.database.methods.transactions import process_payment_with_referral
    ok, err = await process_payment_with_referral(user_id, credit_usdt, "easypay", order_id, EnvKeys.REFERRAL_PERCENT)
    if ok and _notifier_bot is not None:
        try:
            await _notifier_bot.send_message(user_id, f"支付宝充值成功\n实付：{paid_cny:.2f} CNY\n到账：{credit_usdt:.2f} USDT\n汇率：1 USDT = {rate} CNY")
        except Exception as notify_error:
            logger.warning("easypay success notification failed order=%s error=%s", order_id, notify_error)
    return PlainTextResponse("success" if ok or err == "already_processed" else "fail", status_code=200 if ok or err == "already_processed" else 500)


async def cryptopay_webhook(request: Request) -> JSONResponse:
    settings = get_payment_settings()
    body = await request.body()
    from bot.misc.services.gomod_cryptopay import verify_webhook, get_invoice, GoModCryptoPayError
    ts = request.headers.get("X-Cryptopay-Timestamp", "")
    sig = request.headers.get("X-Cryptopay-Signature", "")
    if not settings.get("GOMOD_CRYPTOPAY_WEBHOOK_SECRET") or not verify_webhook(settings["GOMOD_CRYPTOPAY_WEBHOOK_SECRET"], ts, sig, body):
        return JSONResponse({"error": "invalid signature"}, status_code=401)
    try:
        payload = json.loads(body)
    except (ValueError, TypeError):
        return JSONResponse({"error": "invalid json"}, status_code=400)
    event = request.headers.get("X-Cryptopay-Event", "")
    if payload.get("event") != event:
        return JSONResponse({"error": "event header mismatch"}, status_code=400)
    if event != "invoice.confirmed" or payload.get("status") != "confirmed":
        return JSONResponse({"ok": True})
    invoice_id = str(payload.get("invoice_id", ""))
    if payload.get("network") != "bsc" or str(payload.get("symbol", "")).upper() != "USDT" or not invoice_id:
        return JSONResponse({"error": "unexpected asset"}, status_code=400)
    event_id = request.headers.get("X-Cryptopay-Event-Id", "")
    if not event_id:
        return JSONResponse({"error": "missing event id"}, status_code=400)
    try:
        invoice = await get_invoice(invoice_id)
    except GoModCryptoPayError:
        return JSONResponse({"error": "invoice lookup failed"}, status_code=502)
    if invoice.get("status") != "confirmed" or invoice.get("network") != "bsc" or str(invoice.get("symbol", "")).upper() != "USDT":
        return JSONResponse({"error": "invoice mismatch"}, status_code=400)
    if str(invoice.get("pay_amount_units")) != str(payload.get("pay_amount")):
        return JSONResponse({"error": "confirmed amount mismatch"}, status_code=400)
    from bot.database.methods.transactions import process_payment_with_referral
    async with Database().session() as db:
        payment = (await db.execute(sa_select(Payments).where(Payments.provider == "gomod_cryptopay", Payments.external_id == invoice_id))).scalars().first()
        if not payment:
            return JSONResponse({"error": "unknown invoice"}, status_code=404)
        try:
            payment_amount = Decimal(str(payment.amount)).quantize(Decimal("0.01"))
            invoice_amount = Decimal(str(invoice.get("amount"))).quantize(Decimal("0.01"))
        except (InvalidOperation, TypeError, ValueError):
            return JSONResponse({"error": "invalid invoice amount"}, status_code=400)
        if payment_amount != invoice_amount or payment.currency != "USDT":
            logger.error("gomod webhook amount mismatch invoice=%s stored=%s/%s canonical=%s/%s", invoice_id, payment.amount, payment.currency, invoice.get("amount"), invoice.get("symbol"))
            return JSONResponse({"error": "payment amount mismatch"}, status_code=400)
        try:
            amount = Decimal(str(invoice.get("pay_amount"))).quantize(Decimal("0.01"))
        except (InvalidOperation, TypeError, ValueError):
            return JSONResponse({"error": "invalid confirmed pay amount"}, status_code=400)
        if amount < invoice_amount:
            return JSONResponse({"error": "confirmed amount below invoice amount"}, status_code=400)
        # Credit and retain the actual confirmed transfer amount (pay_amount),
        # including gomod's unique cent offset, rather than only base amount.
        payment.amount = amount
        await db.commit()
        user_id = payment.user_id
    ok, err = await process_payment_with_referral(user_id, amount, "gomod_cryptopay", invoice_id, EnvKeys.REFERRAL_PERCENT)
    if not ok and err != "already_processed":
        return JSONResponse({"error": "credit failed", "detail": err}, status_code=500)
    if ok:
        if _notifier_bot is not None:
            try: await _notifier_bot.send_message(user_id, f"✅ BSC USDT 充值到账：{amount} USDT\n订单：{invoice_id}")
            except Exception: pass
        await log_audit("balance_replenish", user_id=user_id, resource_type="Payment", resource_id=invoice_id, details=f"provider=gomod_cryptopay event={event_id} amount={amount} USDT")
    return JSONResponse({"ok": True, "already_processed": not ok})

async def payment_settings_page(request: Request) -> HTMLResponse:
    if not request.session.get("authenticated"):
        return RedirectResponse(url="/admin/login", status_code=303)
    settings = get_payment_settings()
    enabled = settings.get("GOMOD_CRYPTOPAY_ENABLED") == "1"
    saved = request.query_params.get("message") == "saved"
    fields = [
        ("GOMOD_CRYPTOPAY_BSC_ADDRESS", "交易所 BSC 收款地址", "text", "粘贴交易所的 USDT（BEP20）充值地址，格式为 0x 开头的 42 位地址。"),
        ("GOMOD_CRYPTOPAY_CONFIRMATIONS", "链上确认数", "number", "达到此确认数后自动入账，默认 15。"),
        ("GOMOD_CRYPTOPAY_CUSTOM_TEXT", "自定义付款说明", "textarea", "显示在 Bot 付款二维码说明中。支持占位符 {amount}（实际付款金额）、{address}（收款地址）、{confirmations}（确认数）。"),
        ("GOMOD_CRYPTOPAY_API_KEY", "gomod-cryptopay API Key", "password", "服务端内部调用密钥。留空时保留已保存的值。"),
        ("GOMOD_CRYPTOPAY_WEBHOOK_SECRET", "Webhook 签名密钥", "password", "用于校验支付回调。留空时保留已保存的值。"),
        ("EASYPAY_GATEWAY", "易支付网关地址", "url", "商户平台提供的网关根地址，例如 https://pay.example.com。"),
        ("EASYPAY_PID", "易支付商户 PID", "text", "商户后台分配的商户号。"),
        ("EASYPAY_KEY", "易支付商户密钥", "password", "用于下单签名和异步回调验签；留空保留当前密钥。"),
        ("EASYPAY_NOTIFY_URL", "异步通知地址", "url", "留空使用本站默认回调地址。"),
        ("EASYPAY_RETURN_URL", "支付返回地址", "url", "用户完成支付后跳转地址；留空使用默认返回地址。"),
        ("EASYPAY_CNY_PER_USDT", "支付宝汇率（CNY / USDT）", "number", "例如 7.20 表示每 1 USDT 按 7.20 人民币折算；付款成功后按实际人民币到账金额换算 USDT。"),
        ("EASYPAY_CUSTOM_TEXT", "支付宝付款说明", "textarea", "显示在支付宝二维码下方。可用 {cny_amount} 人民币应付金额、{usdt_amount} USDT 预计到账、{rate} 汇率。"),
        ("MIN_TOPUP_USDT", "USDT minimum top-up", "number", "Minimum USDT amount accepted by the Bot; default 0.5."),
        ("MENU_TITLE", "Bot菜单标题", "text", "主菜单顶部标题"),
        ("MENU_SUBTITLE", "Bot菜单说明", "textarea", "主菜单标题下方说明文字")
    ]
    field_html = "".join(
        '<div class="col-12"><label class="form-label fw-semibold" for="'+key+'">'+label+'</label>'
        + ('<textarea class="form-control" id="'+key+'" name="'+key+'" rows="5" maxlength="700">'+str(escape(settings.get(key, "")))+'</textarea>' if kind == "textarea" else '<input class="form-control" id="'+key+'" name="'+key+'" type="'+kind+'" value="'+str(escape(settings.get(key, "")))+'" '+('min="0.0001" max="1000000" step="0.0001"' if key == "EASYPAY_CNY_PER_USDT" else 'min="0.01" max="1000000" step="0.01"' if key == "MIN_TOPUP_USDT" else 'min="1" max="200" step="1"' if kind == "number" else '')+'>')
        + '<div class="form-hint">'+hint+'</div></div>'
        for key, label, kind, hint in fields
    )
    status = '<span class="badge bg-green-lt text-green">收款已开启</span>' if enabled else '<span class="badge bg-yellow-lt text-yellow">尚未开启</span>'
    address = str(escape(settings.get("GOMOD_CRYPTOPAY_BSC_ADDRESS") or "尚未填写"))
    notice = '<div class="alert alert-success">设置已保存，支付服务已请求重启。</div>' if saved else ""
    html = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BSC USDT 收款设置</title><link rel="stylesheet" href="/admin/statics/css/tabler.min.css"><style>body{background:#f4f7fb}.shell{max-width:1080px}.card{border:0;box-shadow:0 8px 28px #1c2b4a12}.form-hint{font-size:.84rem;color:#667085;margin-top:.35rem}.mono{font-family:ui-monospace,monospace;word-break:break-all}.step{display:inline-flex;width:28px;height:28px;align-items:center;justify-content:center;border-radius:50%;background:#eaf2ff;color:#206bc4;font-weight:700;margin-right:.5rem}</style></head><body><main class="container shell py-4 py-md-5">"""+notice+"""<div class="d-flex flex-wrap justify-content-between align-items-start gap-3 mb-4"><div><div class="text-secondary mb-1">支付管理 / BSC USDT</div><h1 class="mb-2">收款设置</h1><p class="text-secondary mb-0">客户使用 BNB Smart Chain（BEP20）支付 USDT，链上款项直接进入你的交易所地址。</p></div><div class="d-flex gap-2"><a class="btn btn-outline-primary" href="/admin/payment-history">查看充值记录</a><a class="btn btn-outline-secondary" href="/admin">返回后台</a></div></div><div class="row g-3 mb-4"><div class="col-md-4"><div class="card card-body h-100"><div class="text-secondary">当前状态</div><div class="mt-2">"""+status+"""</div></div></div><div class="col-md-4"><div class="card card-body h-100"><div class="text-secondary">固定网络与币种</div><div class="h3 mt-2 mb-0">BSC / USDT</div></div></div><div class="col-md-4"><div class="card card-body h-100"><div class="text-secondary">当前收款地址</div><div class="mono mt-2">"""+address+"""</div></div></div></div><div class="row g-4"><div class="col-lg-7"><form class="card" method="post" action="/admin/payment-settings"><div class="card-header"><h2 class="card-title">收款参数</h2></div><div class="card-body"><div class="row g-3">"""+field_html+"""</div><hr><div class="form-check form-switch"><input class="form-check-input" type="checkbox" id="enabled" name="GOMOD_CRYPTOPAY_ENABLED" value="1" """+("checked" if enabled else "")+"""><label class="form-check-label fw-semibold" for="enabled">启用 BSC USDT 充值</label><div class="form-hint">启用前请核对收款地址、API Key 和签名密钥。</div></div></div><div class="card-footer d-flex flex-wrap gap-2"><button class="btn btn-primary" type="submit">保存并应用</button><a class="btn btn-outline-secondary" href="/admin/payment-history">充值记录</a></div></form></div><div class="col-lg-5"><div class="card"><div class="card-header"><h2 class="card-title">操作步骤</h2></div><div class="card-body"><p><span class="step">1</span>从交易所复制 BSC（BEP20）USDT 充值地址。</p><p><span class="step">2</span>填入地址，并确认 API Key 和 webhook 密钥。</p><p><span class="step">3</span>启用并保存，Bot 会生成付款二维码。</p><hr><div class="text-secondary small mb-1">Webhook 回调地址</div><div class="mono small">https://your-domain.example/payment/gomod-cryptopay/webhook</div><div class="alert alert-info mt-3 mb-0">客户需要在 BSC 网络支付二维码上显示的精确 USDT 金额。</div></div></div></div></div></main></body></html>"""
    return HTMLResponse(html)

async def payment_settings_save(request: Request) -> RedirectResponse:
    if not request.session.get("authenticated"):
        return RedirectResponse(url="/admin/login", status_code=303)
    form = await request.form()
    values = get_payment_settings()
    for key in ("GOMOD_CRYPTOPAY_URL", "GOMOD_CRYPTOPAY_API_KEY", "GOMOD_CRYPTOPAY_WEBHOOK_SECRET", "GOMOD_CRYPTOPAY_BSC_ADDRESS", "GOMOD_CRYPTOPAY_CONFIRMATIONS", "GOMOD_CRYPTOPAY_CUSTOM_TEXT", "EASYPAY_GATEWAY", "EASYPAY_PID", "EASYPAY_KEY", "EASYPAY_NOTIFY_URL", "EASYPAY_RETURN_URL", "EASYPAY_CNY_PER_USDT", "EASYPAY_CUSTOM_TEXT", "MIN_TOPUP_USDT", "MENU_TITLE", "MENU_SUBTITLE"):
        submitted = str(form.get(key, "")).strip()
        if key in ("GOMOD_CRYPTOPAY_CUSTOM_TEXT", "EASYPAY_CUSTOM_TEXT", "MENU_SUBTITLE") and key in form:
            values[key] = submitted
        elif submitted:
            values[key] = submitted
    values["GOMOD_CRYPTOPAY_ENABLED"] = "1" if form.get("GOMOD_CRYPTOPAY_ENABLED") == "1" else "0"
    try:
        min_topup = Decimal(values.get("MIN_TOPUP_USDT", "0"))
        if min_topup <= 0 or min_topup > Decimal("1000000"):
            return HTMLResponse("Minimum USDT top-up must be between 0 and 1000000.", status_code=400)
        values["MIN_TOPUP_USDT"] = format(min_topup.quantize(Decimal("0.01")), "f")
        rate_value = Decimal(values.get("EASYPAY_CNY_PER_USDT", "0"))
        if rate_value <= 0 or rate_value > Decimal("1000000"):
            return HTMLResponse("支付宝汇率必须是大于 0 且不超过 1000000 的数字。", status_code=400)
    except (InvalidOperation, ValueError):
        return HTMLResponse("支付宝汇率格式无效，请输入例如 6.6500。", status_code=400)
    try:
        if values["GOMOD_CRYPTOPAY_ENABLED"] == "1":
            addr = values["GOMOD_CRYPTOPAY_BSC_ADDRESS"]
            if not addr.startswith("0x") or len(addr) != 42:
                return HTMLResponse("BSC 收款地址格式错误：请输入 0x 开头的 42 位地址。", status_code=400)
            if not values["GOMOD_CRYPTOPAY_API_KEY"] or not values["GOMOD_CRYPTOPAY_WEBHOOK_SECRET"]:
                return HTMLResponse("启用前请填写 API Key 和 Webhook 签名密钥。", status_code=400)
            from bot.misc.cryptopay_config import update_cryptopay_runtime_config
            update_cryptopay_runtime_config(values)
    except (ValueError, RuntimeError) as exc:
        return HTMLResponse("配置未应用："+str(escape(str(exc))), status_code=400)
    save_payment_settings(values)
    import subprocess
    try:
        result = subprocess.run(["docker", "restart", "telegramshop_cryptopay_1"], capture_output=True, timeout=30)
        if result.returncode != 0:
            logger.error("gomod-cryptopay restart failed: %s", result.stderr.decode("utf-8", "replace")[:300])
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.error("gomod-cryptopay restart failed: %s", exc)
    await log_audit("gomod_cryptopay_settings_updated", details="BSC USDT settings saved", ip_address=_client_ip(request))
    return RedirectResponse(url="/admin/crypto-settings?message=saved", status_code=303)

async def payment_history_page(request: Request) -> HTMLResponse:
    if not request.session.get("authenticated"):
        return RedirectResponse(url="/admin/login", status_code=303)
    channel = request.query_params.get("channel", "gomod")
    status_filter = request.query_params.get("status", "all")
    async with Database().session() as db:
        query = sa_select(Payments).order_by(Payments.created_at.desc()).limit(500)
        if channel == "gomod": query = query.where(Payments.provider == "gomod_cryptopay")
        elif channel == "legacy": query = query.where(Payments.provider.notin_(["gomod_cryptopay", "easypay"]))
        elif channel == "easypay": query = query.where(Payments.provider == "easypay")
        if status_filter in ("pending", "succeeded", "failed"): query = query.where(Payments.status == status_filter)
        rows = (await db.execute(query)).scalars().all()
        gomod_count = (await db.execute(sa_select(func.count()).select_from(Payments).where(Payments.provider == "gomod_cryptopay"))).scalar() or 0
        pending_count = (await db.execute(sa_select(func.count()).select_from(Payments).where(Payments.provider == "gomod_cryptopay", Payments.status == "pending"))).scalar() or 0
        success_count = (await db.execute(sa_select(func.count()).select_from(Payments).where(Payments.provider == "gomod_cryptopay", Payments.status == "succeeded"))).scalar() or 0
    orphan_rows = []
    if channel in ("gomod", "orphans", "all"):
        try:
            import asyncpg
            cfg_path = __import__("pathlib").Path("/app/data/cryptopay/config.json")
            cp_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            dsn = cp_cfg["postgres"]["dsn"].replace("postgres://", "postgresql://", 1)
            conn = await asyncpg.connect(dsn=dsn, timeout=5)
            try:
                orphan_rows = await conn.fetch("""SELECT o.id, o.network, o.tx_hash, o.log_index, o.contract_address, o.from_address, o.to_address, o.amount, o.block_number, o.block_time, o.reason, o.created_at, i.id AS candidate_invoice_id, i.status AS candidate_invoice_status, i.pay_amount AS candidate_pay_amount FROM cp_orphan_transfers o LEFT JOIN LATERAL (SELECT id,status,pay_amount FROM cp_invoices WHERE network=o.network AND o.block_time >= created_at - interval '5 minutes' AND o.block_time <= expires_at + interval '1 day' ORDER BY CASE WHEN pay_amount=o.amount THEN 0 ELSE 1 END, abs(pay_amount-o.amount), abs(extract(epoch from (created_at-o.block_time))) LIMIT 1) i ON true ORDER BY o.created_at DESC LIMIT 300""")
            finally:
                await conn.close()
        except Exception as exc:
            logger.exception("Failed to load gomod orphan transfers: %s", type(exc).__name__)
    if channel == "orphans": rows = []
    orphan_count = len(orphan_rows)
    if status_filter == "orphans": rows = []
    def badge(status):
        labels = {"pending": ("待付款", "bg-yellow-lt text-yellow"), "succeeded": ("已到账", "bg-green-lt text-green"), "failed": ("失败", "bg-red-lt text-red"), "orphan": ("孤儿转账 / 待人工核对", "bg-orange-lt text-orange")}
        label, css = labels.get(status, (str(status), "bg-secondary-lt text-secondary"))
        return '<span class="badge '+css+'">'+str(escape(label))+'</span>'
    payment_rows = "".join('<tr><td class="text-secondary">P-'+str(p.id)+'</td><td>'+str(p.user_id or "—")+'</td><td><span class="badge '+("bg-blue-lt text-blue" if p.provider == "gomod_cryptopay" else "bg-purple-lt text-purple" if p.provider == "easypay" else "bg-secondary-lt text-secondary")+'">'+("BSC USDT" if p.provider == "gomod_cryptopay" else "易支付" if p.provider == "easypay" else str(escape(p.provider)))+'</span></td><td class="font-monospace small">'+str(escape(p.external_id))+'</td><td class="fw-semibold">'+str(p.amount)+' '+str(escape(p.currency))+'</td><td>'+badge(p.status)+'</td><td class="text-secondary text-nowrap">'+str(p.created_at)+'</td></tr>' for p in rows)
    orphan_html = "".join(
        '<tr class="table-warning"><td class="text-secondary">O-'+str(r["id"])
        +'</td><td>—</td><td><span class="badge bg-orange-lt text-orange">孤儿转账 / '+str(escape(str(r["network"]).upper()))+'</span></td>'
        +'<td class="font-monospace small">'+str(escape(r["tx_hash"]))+' #'+str(r["log_index"])
        +'</td><td class="fw-semibold">'+(format(Decimal(str(r["amount"])) / Decimal(10**18), "f")+' USDT' if r["network"] == "bsc" else str(escape(str(r["amount"])))+' raw units')+'</td>'
        +'<td>'+badge("orphan")+'<div class="small text-secondary mt-1">'+str(escape(r["reason"] or "unknown"))+'</div>'
        +(( '<div class="small mt-1">候选发票 <span class="font-monospace">'+str(escape(r["candidate_invoice_id"]))+'</span> / '+str(escape(r["candidate_invoice_status"]))+'；应付 '+format(Decimal(str(r["candidate_pay_amount"]))/Decimal(10**18),"f")+' USDT</div>') if r["candidate_invoice_id"] and r["network"] == "bsc" else '')
        +'</td><td class="text-secondary text-nowrap">'+str(r["created_at"])+'</td></tr>'
        for r in orphan_rows
    )
    body = payment_rows + orphan_html
    if not body: body = '<tr><td colspan="7" class="text-center text-secondary py-5">当前筛选条件下没有充值记录</td></tr>'
    def sel(value, target): return "selected" if value == target else ""
    html = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>充值与孤儿转账</title><link rel="stylesheet" href="/admin/statics/css/tabler.min.css"><style>body{background:#f4f7fb}.shell{max-width:1450px}.card{border:0;box-shadow:0 8px 28px #1c2b4a12}.table td,.table th{vertical-align:middle}.font-monospace{max-width:260px;overflow-wrap:anywhere}</style></head><body><main class="container-fluid shell px-3 px-lg-5 py-4"><div class="d-flex flex-wrap justify-content-between align-items-start gap-3 mb-4"><div><div class="text-secondary mb-1">支付管理 / 订单与链上到账</div><h1 class="mb-1">充值记录与孤儿转账</h1><div class="text-secondary">孤儿转账表示链上有到账，但没有匹配到有效发票或自动入账失败；请核对交易哈希和原因。</div></div><div class="d-flex gap-2"><a class="btn btn-primary" href="/admin/crypto-settings">BSC USDT 设置</a><a class="btn btn-outline-primary" href="/admin/payment-history?channel=easypay">易支付记录</a><a class="btn btn-warning" href="/admin/orphan-credit">孤儿充值补账</a><a class="btn btn-outline-secondary" href="/admin">返回后台</a></div></div><div class="row g-3 mb-4"><div class="col-sm-3"><div class="card card-body"><div class="text-secondary">BSC USDT 订单</div><div class="h2 mb-0 mt-2">"""+str(gomod_count)+"""</div></div></div><div class="col-sm-3"><div class="card card-body"><div class="text-secondary">等待付款</div><div class="h2 mb-0 mt-2 text-yellow">"""+str(pending_count)+"""</div></div></div><div class="col-sm-3"><div class="card card-body"><div class="text-secondary">已到账</div><div class="h2 mb-0 mt-2 text-green">"""+str(success_count)+"""</div></div></div><div class="col-sm-3"><div class="card card-body"><div class="text-secondary">孤儿转账（待核对）</div><div class="h2 mb-0 mt-2 text-orange">"""+str(orphan_count)+"""</div></div></div></div><div class="card"><div class="card-header"><h2 class="card-title">订单与链上转账</h2><div class="ms-auto"><form class="d-flex flex-wrap gap-2" method="get"><select class="form-select" name="channel"><option value="gomod" """+sel(channel,"gomod")+""">BSC USDT + 孤儿转账</option><option value="orphans" """+sel(channel,"orphans")+""">仅孤儿转账</option><option value="easypay" """+sel(channel,"easypay")+""">易支付</option><option value="all" """+sel(channel,"all")+""">所有渠道 + 孤儿转账</option><option value="legacy" """+sel(channel,"legacy")+""">旧支付渠道</option></select><select class="form-select" name="status"><option value="all" """+sel(status_filter,"all")+""">所有状态</option><option value="pending" """+sel(status_filter,"pending")+""">待付款</option><option value="succeeded" """+sel(status_filter,"succeeded")+""">已到账</option><option value="failed" """+sel(status_filter,"failed")+""">失败</option><option value="orphans" """+sel(status_filter,"orphans")+""">孤儿转账</option></select><button class="btn btn-outline-primary" type="submit">筛选</button></form></div></div><div class="table-responsive"><table class="table table-vcenter card-table"><thead><tr><th>记录 ID</th><th>客户 Telegram ID</th><th>类型</th><th>订单 / 交易哈希</th><th>金额</th><th>状态 / 原因</th><th>时间</th></tr></thead><tbody>"""+body+"""</tbody></table></div><div class="card-footer text-secondary small">孤儿转账来自 gomod-cryptopay 的 cp_orphan_transfers；这里只展示链上到账明细，不代表已经给用户入账。</div></div></main></body></html>"""
    return HTMLResponse(html)



async def orphan_credit_page(request: Request) -> HTMLResponse:
    if not request.session.get("authenticated"):
        return RedirectResponse(url="/admin/login", status_code=303)
    message = ""
    if request.method == "POST":
        form = await request.form()
        provider = str(form.get("provider", "gomod_cryptopay")).strip()
        external_id = str(form.get("external_id", "")).strip()
        telegram_id = str(form.get("telegram_id", "")).strip()
        try:
            uid = int(telegram_id)
            if uid <= 0 or not external_id:
                raise ValueError("请填写 Telegram ID 和订单号/交易哈希")
            async with Database().session() as db:
                user = (await db.execute(sa_select(User).where(User.telegram_id == uid))).scalars().first()
            if not user:
                raise ValueError("该 Telegram ID 不存在，先让客户在 Bot 注册")
            from bot.database.methods.transactions import process_payment_with_referral
            if provider == "gomod_cryptopay":
                import asyncpg
                cfg = json.loads(__import__("pathlib").Path("/app/data/cryptopay/config.json").read_text(encoding="utf-8"))
                conn = await asyncpg.connect(dsn=cfg["postgres"]["dsn"].replace("postgres://", "postgresql://", 1), timeout=8)
                try:
                    orphan = await conn.fetchrow("SELECT id, network, tx_hash, amount, reason FROM cp_orphan_transfers WHERE tx_hash=$1 ORDER BY id DESC LIMIT 1", external_id)
                finally:
                    await conn.close()
                if not orphan:
                    raise ValueError("找不到这笔孤儿链上交易")
                payment_key = f"orphan_gomod:{orphan['id']}"
                if orphan["network"] != "bsc":
                    raise ValueError(f"该孤儿记录网络为 {orphan['network']}，不是 BSC USDT；unknown_asset 记录不能按 USDT 入账")
                amount = (Decimal(str(orphan["amount"])) / Decimal(10**18)).quantize(Decimal("0.01"))
                if amount <= 0 or amount > Decimal("1000000"):
                    raise ValueError("孤儿记录 USDT 金额异常，已停止入账")
                async with Database().session() as db:
                    prior = (await db.execute(sa_select(Payments).where(Payments.provider == "gomod_cryptopay", Payments.external_id == payment_key))).scalars().first()
                    if prior and prior.status == "succeeded": raise ValueError("这笔孤儿交易已经入账，系统不会重复记账")
                ok, err = await process_payment_with_referral(uid, amount, "gomod_cryptopay", payment_key, EnvKeys.REFERRAL_PERCENT)
                message = f"处理结果：{amount} USDT 已入账 Telegram ID {uid}" if ok else f"处理结果：{err}"
            elif provider == "easypay":
                settings = get_payment_settings()
                from urllib.parse import urlencode
                import urllib.request
                query_url = settings["EASYPAY_GATEWAY"].rstrip("/") + "/api.php?" + urlencode({"act":"order", "pid":settings["EASYPAY_PID"], "key":settings["EASYPAY_KEY"], "out_trade_no":external_id})
                platform = json.loads(urllib.request.urlopen(query_url, timeout=10).read())
                if platform.get("status") != 1: raise ValueError("易支付平台尚未确认该订单成功")
                cny = Decimal(str(platform.get("money", "0"))).quantize(Decimal("0.01")); rate = Decimal(settings.get("EASYPAY_CNY_PER_USDT", "0")); usdt = (cny / rate).quantize(Decimal("0.01"))
                async with Database().session() as db:
                    pmt = (await db.execute(sa_select(Payments).where(Payments.provider == "easypay", Payments.external_id == external_id).with_for_update())).scalars().first()
                    if not pmt: raise ValueError("商城找不到该易支付订单")
                    if pmt.status == "succeeded": raise ValueError("该订单已经入账，系统不会重复记账")
                    if Decimal(str(pmt.amount)).quantize(Decimal("0.01")) != cny: raise ValueError("平台金额与商城订单金额不一致")
                    pmt.user_id = uid; pmt.amount = usdt; pmt.currency = "USDT"; await db.commit()
                ok, err = await process_payment_with_referral(uid, usdt, "easypay", external_id, EnvKeys.REFERRAL_PERCENT)
                message = f"处理结果：{cny} CNY 折算 {usdt} USDT，已入账 Telegram ID {uid}" if ok else f"处理结果：{err}"
            else: raise ValueError("不支持的支付渠道")
        except Exception as exc:
            logger.exception("orphan credit failed")
            message = "处理失败：" + str(exc)
    return HTMLResponse("""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>孤儿充值补账</title><link rel="stylesheet" href="/admin/statics/css/tabler.min.css"></head><body><main class="container py-5" style="max-width:760px"><a href="/admin/payment-history">← 支付历史</a><div class="card mt-3"><div class="card-header"><h2 class="card-title">孤儿充值一键入账</h2></div><div class="card-body">""" + (f'<div class="alert alert-info">{escape(message)}</div>' if message else '') + """<form method="post"><label class="form-label">客户 Telegram ID</label><input class="form-control mb-3" name="telegram_id" required placeholder="例如 123456789"><label class="form-label">支付渠道</label><select class="form-select mb-3" name="provider"><option value="gomod_cryptopay">BSC USDT（交易哈希）</option><option value="easypay">支付宝易支付（商户订单号）</option></select><label class="form-label">交易哈希 / 商户订单号</label><input class="form-control mb-3" name="external_id" required placeholder="填写客户提供的交易标识"><div class="text-secondary small mb-3">系统会先验证链上孤儿记录或易支付平台成功状态，再按 Telegram ID 定向入账；已处理记录不会重复入账。</div><button class="btn btn-primary" type="submit">验证并一键入账</button></form></div></div></main></body></html>""")

# Health & Metrics Endpoints
async def health_check(request: Request) -> JSONResponse:
    db_ok = True
    try:
        async with Database().session() as s:
            await s.execute(text("SELECT 1"))
    except Exception as e:
        logger.error(f"Health check database error: {e}")
        db_ok = False

    status_code = 200 if db_ok else 503
    if not request.session.get("authenticated"):
        return JSONResponse(
            {"status": "healthy" if db_ok else "unhealthy"},
            status_code=status_code,
        )

    # Authenticated operators get the full diagnostic view.
    health_status = {
        "status": "healthy" if db_ok else "unhealthy",
        "checks": {"database": "ok" if db_ok else "error"},
    }

    cache = get_cache_manager()
    if cache:
        health_status["checks"]["redis"] = "ok" if cache._healthy else "degraded"
    else:
        health_status["checks"]["redis"] = "not configured"

    metrics = get_metrics()
    if metrics:
        health_status["checks"]["metrics"] = "ok"
        health_status["uptime"] = metrics.get_metrics_summary()["uptime_seconds"]

    return JSONResponse(health_status, status_code=status_code)


async def prometheus_metrics(request: Request) -> PlainTextResponse:
    if not request.session.get("authenticated"):
        return PlainTextResponse("Unauthorized", status_code=401)
    metrics = get_metrics()
    if not metrics:
        return PlainTextResponse("# Metrics not initialized\n", status_code=503)
    return PlainTextResponse(metrics.export_to_prometheus(), media_type="text/plain")


async def metrics_json(request: Request) -> JSONResponse:
    if not request.session.get("authenticated"):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    metrics = get_metrics()
    if not metrics:
        return JSONResponse({"error": "Metrics not initialized"}, status_code=503)
    return JSONResponse(metrics.get_metrics_summary(), status_code=200)


# App Factory
def create_admin_app(bot: Any = None) -> Starlette:
    """Build the admin panel app."""
    set_notifier_bot(bot)

    from bot.web.export import export_routes

    async def root_redirect(request: Request) -> RedirectResponse:
        return RedirectResponse(url="/admin")

    routes = [
        Route("/", root_redirect),
        Route("/health", health_check),
        Route("/metrics", metrics_json),
        Route("/metrics/prometheus", prometheus_metrics),
        Route("/admin/import-stock", import_stock_web, methods=["POST"], name="stock_import"),
        Route("/admin/payment-settings", payment_settings_page, methods=["GET"], name="payment_settings"),
        Route("/admin/gomod-cryptopay", payment_settings_page, methods=["GET"], name="gomod_cryptopay_settings"),
        Route("/admin/crypto-settings", payment_settings_page, methods=["GET"], name="crypto_settings"),
        Route("/admin/easypay-settings", payment_settings_page, methods=["GET"], name="easypay_settings"),
        Route("/admin/payment-settings", payment_settings_save, methods=["POST"], name="payment_settings_save"),
        Route("/admin/payment-history", payment_history_page, methods=["GET"], name="payment_history"),
        Route("/admin/orphan-credit", orphan_credit_page, methods=["GET", "POST"], name="orphan_credit"),
        Route("/payment/gomod-cryptopay/webhook", cryptopay_webhook, methods=["POST"], name="gomod_cryptopay_webhook"),
        Route("/payment/easypay/notify", easypay_notify, methods=["GET", "POST"], name="easypay_notify"),
    ] + export_routes

    app = Starlette(routes=routes)
    app.add_middleware(
        SessionMiddleware,
        secret_key=EnvKeys.SECRET_KEY,
        max_age=1800,
        https_only=EnvKeys.session_cookie_secure(),
        same_site="strict",
    )

    auth_backend = AdminAuth(secret_key=EnvKeys.SECRET_KEY)
    admin = Admin(
        app,
        engine=Database().engine,
        authentication_backend=auth_backend,
        title="Telegram Shop Admin",
        # Override the (blank) SQLAdmin index page with our help/cheat-sheet.
        templates_dir=os.path.join(os.path.dirname(__file__), "templates"),
    )

    admin.add_view(UserAdmin)
    admin.add_view(RoleAdmin)
    admin.add_view(CategoryAdmin)
    admin.add_view(GoodsAdmin)
    admin.add_view(ItemValuesAdmin)
    admin.add_view(BoughtGoodsAdmin)
    admin.add_view(OperationsAdmin)
    admin.add_view(PaymentsAdmin)
    admin.add_view(ReferralEarningsAdmin)
    admin.add_view(AuditLogAdmin)
    admin.add_view(PromoCodeAdmin)
    admin.add_view(CartItemsAdmin)
    if EnvKeys.REVIEWS_ENABLED == "1":
        admin.add_view(ReviewsAdmin)

    return app

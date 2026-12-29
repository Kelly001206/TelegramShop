from dataclasses import dataclass

from aiogram.filters import BaseFilter
from aiogram.types import Message, CallbackQuery

from bot.database.methods import check_role_cached
from bot.misc import EnvKeys
from bot.misc.payment_settings import get_payment_settings
from decimal import Decimal, InvalidOperation


@dataclass
class ValidAmountFilter(BaseFilter):
    """
    Validation of the replenishment amount (used in FSM steps).
    """
    min_amount: Decimal = Decimal("0.5")
    max_amount: Decimal = Decimal(str(EnvKeys.MAX_AMOUNT))

    async def __call__(self, message: Message) -> bool:
        text: str = (message.text or "").strip()
        try:
            value = Decimal(text)
            configured_min = Decimal(get_payment_settings().get("MIN_TOPUP_USDT", "0.5"))
        except (InvalidOperation, ValueError):
            return False
        return value >= configured_min and value <= self.max_amount


@dataclass
class HasPermissionFilter(BaseFilter):
    """
    Filter for the presence of a certain permission for the user (bit mask).
    All specified bits must be set (AND semantics).
    """
    permission: int

    async def __call__(self, event: Message | CallbackQuery) -> bool:
        user_id = event.from_user.id
        # check_role_cached(user_id) returns int (bitmask of rights) or None
        user_permissions: int = await check_role_cached(user_id) or 0
        return (user_permissions & self.permission) == self.permission


@dataclass
class HasAnyPermissionFilter(BaseFilter):
    """
    Filter that passes if user has ANY of the specified permission bits (OR semantics).
    """
    permissions: int

    async def __call__(self, event: Message | CallbackQuery) -> bool:
        user_id = event.from_user.id
        user_permissions: int = await check_role_cached(user_id) or 0
        return (user_permissions & self.permissions) != 0

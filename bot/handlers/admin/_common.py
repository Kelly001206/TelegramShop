from html import escape as _esc

from bot.i18n import localize
from bot.logger_mesh import logger
from bot.misc import EnvKeys

# Numeric(12, 2) leaves 10 integer digits; anything larger is a DB error. Shared by the add and the update flows so they cannot drift.
MAX_ITEM_PRICE = 99_999_999


def parse_price(text: str) -> int | None:
    """Parse an item price from admin input. None if it is not a usable price.
    """
    price_text = (text or "").strip()
    if not (price_text.isascii() and price_text.isdigit()):
        return None
    price = int(price_text)
    if price < 1 or price > MAX_ITEM_PRICE:
        return None
    return price


async def _notify_restock_safe(bot, item_name: str) -> None:
    """Fire restock notifications, never letting a failure break the stock add."""
    from bot.misc.services.restock_notifier import notify_restock
    try:
        await notify_restock(bot, item_name)
    except Exception:
        logger.exception("restock notification failed for %r", item_name)


def user_profile_lines(user, first_name, target_id, *, overall_balance,
                       items_count, role, referrals, include_referral_id):
    """Build the common user-profile text lines shared by the admin profile views.

    Returns a list of lines (join with ``"\n"``). ``include_referral_id`` inserts
    the referral_id line — the read-only show-user view includes it, the
    action-panel view does not. Callers append their own extra lines afterward
    (blocked status, earnings stats).
    """
    lines = [
        localize('profile.caption', name=_esc(str(first_name or '')), id=target_id),
        '',
        localize('profile.id', id=target_id),
        localize('profile.balance', amount=user.get('balance'), currency=EnvKeys.PAY_CURRENCY),
        localize('profile.total_topup', amount=overall_balance, currency=EnvKeys.PAY_CURRENCY),
        localize('profile.purchased_count', count=items_count),
        '',
    ]
    if include_referral_id:
        lines.append(localize('profile.referral_id', id=user.get('referral_id')))
    lines += [
        localize('admin.users.referrals', count=referrals),
        localize('admin.users.role', role=role),
        localize('profile.registration_date', dt=user.get('registration_date')),
    ]
    return lines


def parse_stock_rows(rows: list[list[object]]) -> list[str]:
    """Extract stock values by header, not by blindly taking column A.

    The admin export has columns id, item_id, value, is_infinity, so importing
    that file must select the value column and skip the header/metadata columns.
    Files without a header remain compatible with the one-value-per-row format.
    """
    clean = [[str(cell).strip() for cell in row] for row in rows]
    clean = [row for row in clean if any(row)]
    if not clean:
        return []
    header = [cell.casefold().replace(" ", "_") for cell in clean[0]]
    header_names = {"value", "卡密", "账号", "库存", "账号/卡密", "account", "username", "card", "code"}
    value_index = next((i for i, cell in enumerate(header) if cell in header_names), None)
    has_header = value_index is not None or ("id" in header and "item_id" in header)
    if value_index is None and has_header and "id" in header and "item_id" in header:
        value_index = header.index("value") if "value" in header else 2
    if value_index is None:
        value_index = 0
    data = clean[1:] if has_header else clean
    return [row[value_index].strip() for row in data if len(row) > value_index and row[value_index].strip()]


async def collect_stock_values(message) -> list[str]:
    """Read one stock value per line from text, TXT, CSV, or XLSX."""
    if not message.document:
        return parse_stock_rows([[(message.text or "").strip()]])
    document = message.document
    filename = (document.file_name or "").lower()
    if not filename.endswith((".txt", ".csv", ".xlsx")):
        return []
    file = await message.bot.get_file(document.file_id)
    import io, csv
    buffer = io.BytesIO()
    await message.bot.download_file(file.file_path, destination=buffer)
    payload = buffer.getvalue()
    if filename.endswith(".xlsx"):
        from openpyxl import load_workbook
        workbook = load_workbook(io.BytesIO(payload), read_only=True, data_only=True)
        rows = []
        for sheet in workbook.worksheets:
            rows.extend([list(row) for row in sheet.iter_rows(values_only=True)])
        return parse_stock_rows(rows)
    raw = payload.decode("utf-8-sig", errors="replace")
    if filename.endswith(".csv"):
        return parse_stock_rows(list(csv.reader(io.StringIO(raw))))
    return parse_stock_rows([[line] for line in raw.splitlines()])


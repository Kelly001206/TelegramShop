from bot.misc.payment_settings import get_payment_settings
from bot.misc.services.gomod_cryptopay import create_invoice as create_gomod_invoice, invoice_checkout_url, cancel_invoice as cancel_gomod_invoice, GoModCryptoPayError
import hashlib
import json
from decimal import Decimal, ROUND_HALF_UP
from sqlalchemy import select

from aiogram import Router, F
from aiogram.types import CallbackQuery, Message, PreCheckoutQuery, SuccessfulPayment, BufferedInputFile
from aiogram.fsm.context import FSMContext
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

from bot.database import Database
from bot.database.models import Payments
from bot.database.methods import get_user_referral, buy_item_transaction, process_payment_with_referral, create_pending_payment
from bot.keyboards import back, payment_menu, close, get_payment_choice
from bot.logger_mesh import logger
from bot.database.methods.audit import log_audit
from bot.database.methods.cache_utils import safe_create_task
from bot.misc import EnvKeys, ItemPurchaseRequest, validate_telegram_id, validate_money_amount, PaymentRequest
from bot.handlers.other import _any_payment_method_enabled, is_safe_item_name, caller_name
from bot.misc.metrics import get_metrics
from bot.misc.services import CryptoPayAPI, CryptoPayAPIError, send_stars_invoice, send_fiat_invoice
from bot.misc.services.payment import _minor_units_for, payload_amount, EasyPayAPI
from bot.filters import ValidAmountFilter
from bot.i18n import localize, esc
from bot.states import BalanceStates

router = Router()


async def _notify_referrer_bonus(bot, user_id: int, amount: Decimal | int, payer_name: str, payer_id: int):
    """Send referral bonus notification to the referrer if applicable."""
    referral_id = await get_user_referral(user_id)
    if not referral_id or not EnvKeys.REFERRAL_PERCENT:
        return
    try:
        clamped_percent = min(max(EnvKeys.REFERRAL_PERCENT, 0), 99)
        bonus = (Decimal(clamped_percent) / Decimal(100) * Decimal(amount)).quantize(Decimal("0.01"))
        if bonus > 0:
            await bot.send_message(
                referral_id,
                localize('payments.referral.bonus',
                         amount=bonus, name=esc(payer_name),
                         id=payer_id, currency=EnvKeys.PAY_CURRENCY),
                reply_markup=close()
            )
    except (TelegramBadRequest, TelegramForbiddenError) as e:
        logger.error(f"Failed to send referral notification to user {referral_id}: {e}")


@router.callback_query(F.data == "replenish_balance")
async def replenish_balance_callback_handler(call: CallbackQuery, state: FSMContext):
    """Ask user for the amount if at least one payment method is enabled."""
    if not _any_payment_method_enabled():
        await call.answer(localize("payments.not_configured"), show_alert=True)
        return

    prompt = localize("payments.replenish_prompt", currency=EnvKeys.PAY_CURRENCY)
    try:
        if call.message.photo:
            await call.message.edit_caption(caption=prompt, reply_markup=back("profile"))
        else:
            await call.message.edit_text(prompt, reply_markup=back("profile"))
    except Exception:
        await call.message.answer(prompt, reply_markup=back("profile"))
    await state.set_state(BalanceStates.waiting_amount)
    await call.answer()


@router.message(BalanceStates.waiting_amount, ValidAmountFilter())
async def replenish_balance_amount(message: Message, state: FSMContext):
    """Store amount and show payment methods."""
    try:
        # Validate amount using Pydantic
        configured_min = Decimal(get_payment_settings().get("MIN_TOPUP_USDT", "0.5"))
        amount = validate_money_amount(
            message.text,
            min_amount=configured_min,
            max_amount=Decimal(EnvKeys.MAX_AMOUNT)
        )

        await state.update_data(amount=str(amount))

        if get_payment_settings().get("GOMOD_CRYPTOPAY_ENABLED") == "1":
            await message.answer(localize("payments.method_choose"), reply_markup=get_payment_choice())
        else:
            await message.answer(localize("payments.not_configured"), reply_markup=back("profile"))
        await state.set_state(BalanceStates.waiting_payment)

    except ValueError:
        await message.answer(
            localize("payments.replenish_invalid",
                     min_amount=get_payment_settings().get("MIN_TOPUP_USDT", "0.5"),
                     max_amount=EnvKeys.MAX_AMOUNT,
                     currency=EnvKeys.PAY_CURRENCY),
            reply_markup=back('replenish_balance')
        )


@router.message(BalanceStates.waiting_amount)
async def invalid_amount(message: Message, state: FSMContext):
    """
    Tell user the amount is invalid.
    """
    await message.answer(
        localize("payments.replenish_invalid",
                 min_amount=get_payment_settings().get("MIN_TOPUP_USDT", "0.5"),
                 max_amount=EnvKeys.MAX_AMOUNT,
                 currency=EnvKeys.PAY_CURRENCY),
        reply_markup=back('replenish_balance')
    )


@router.callback_query(
    BalanceStates.waiting_payment,
    F.data.in_(["pay_cryptopay", "pay_stars", "pay_fiat", "pay_easypay"])
)
async def process_replenish_balance(call: CallbackQuery, state: FSMContext):
    """Create an invoice for the chosen payment method."""
    data = await state.get_data()
    amount = data.get('amount')

    if amount is None:
        await call.answer(localize("payments.session_expired"), show_alert=True)
        await call.message.edit_text(localize("menu.title"), reply_markup=back('back_to_menu'))
        await state.clear()
        return

    # Map callback data to provider
    provider_map = {
        "pay_cryptopay": "gomod_cryptopay",
        "pay_stars": "stars",
        "pay_fiat": "fiat",
        "pay_easypay": "easypay"
    }
    provider = provider_map.get(call.data)

    try:
        # Validate payment request
        payment_request = PaymentRequest(
            amount=Decimal(amount),
            currency=EnvKeys.PAY_CURRENCY,
            provider=provider
        )

        amount_dec = payment_request.amount
        ttl_seconds = int(EnvKeys.PAYMENT_TIME)

        if call.data == "pay_cryptopay":
            settings = get_payment_settings()
            if settings["GOMOD_CRYPTOPAY_ENABLED"] != "1":
                await call.answer(localize("payments.not_configured"), show_alert=True)
                return
            order_id = f"tg_{call.from_user.id}_{__import__('uuid').uuid4().hex}"
            try:
                invoice = await create_gomod_invoice(amount=amount_dec, external_id=order_id)
                invoice_id = str(invoice["id"])
                pay_amount = format(Decimal(str(invoice.get("pay_amount", amount_dec))).quantize(Decimal("0.01")), ".2f")
                pay_address = str(invoice["pay_address"])
                pay_uri = pay_address
                await create_pending_payment("gomod_cryptopay", invoice_id, call.from_user.id, Decimal(str(invoice.get("amount", amount_dec))), "USDT")
                await state.update_data(invoice_id=invoice_id, payment_type="gomod_cryptopay")
                import io, qrcode
                qr = qrcode.QRCode(box_size=9, border=4)
                qr.add_data(pay_uri)
                qr.make(fit=True)
                qr_image = qr.make_image(fill_color="black", back_color="white").convert("RGB")
                from PIL import Image, ImageDraw, ImageFont
                label = f"PAY EXACTLY  {pay_amount} USDT"
                font = ImageFont.load_default(size=30)
                pad_x, pad_y = 18, 16
                probe = ImageDraw.Draw(Image.new("RGB", (1, 1), "white"))
                bbox = probe.textbbox((0, 0), label, font=font, stroke_width=0)
                label_w, label_h = bbox[2] - bbox[0], bbox[3] - bbox[1]
                canvas_w = max(qr_image.width, label_w + pad_x * 2)
                band_h = label_h + pad_y * 2
                canvas = Image.new("RGB", (canvas_w, qr_image.height + band_h), "white")
                canvas.paste(qr_image, ((canvas_w - qr_image.width) // 2, 0))
                draw = ImageDraw.Draw(canvas)
                text_x = (canvas_w - label_w) // 2 - bbox[0]
                text_y = qr_image.height + pad_y - bbox[1]
                draw.text((text_x, text_y), label, fill="black", font=font)
                output = io.BytesIO(); canvas.save(output, format="PNG"); output.seek(0)
                custom_text = settings.get("GOMOD_CRYPTOPAY_CUSTOM_TEXT", "").strip()
                if custom_text:
                    from html import escape as html_escape
                    custom_caption = html_escape(custom_text).replace("{amount}", pay_amount).replace("{address}", html_escape(pay_address)).replace("{confirmations}", str(settings["GOMOD_CRYPTOPAY_CONFIRMATIONS"]))
                    caption = localize("payments.gomod.qr_caption", amount=pay_amount, currency="USDT", address=pay_address, confirmations=settings["GOMOD_CRYPTOPAY_CONFIRMATIONS"]) + "\n\n" + custom_caption
                else:
                    caption = localize("payments.gomod.qr_caption", amount=pay_amount, currency="USDT", address=pay_address, confirmations=settings["GOMOD_CRYPTOPAY_CONFIRMATIONS"])
                await call.message.delete()
                await call.message.answer_photo(BufferedInputFile(output.read(), filename=f"bsc-usdt-{invoice_id}.png"), caption=caption, reply_markup=payment_menu())
            except GoModCryptoPayError as e:
                await log_audit("gomod_cryptopay_invoice_fail", level="ERROR", user_id=call.from_user.id, resource_type="Payment", details=str(e))
                await call.answer(localize("payments.not_configured"), show_alert=True)
                return
            except Exception as e:
                logger.exception("gomod BSC USDT invoice/QR delivery failed: %s", type(e).__name__)
                await log_audit("gomod_cryptopay_invoice_fail", level="ERROR", user_id=call.from_user.id, resource_type="Payment", details=str(e)[:300])
                await call.answer(localize("payments.not_configured"), show_alert=True)
                return

        elif call.data == "pay_easypay":
            try:
                import secrets, hashlib
                order_id = f"ep_{call.from_user.id}_{int(__import__('time').time())}_{secrets.token_hex(2)}"
                notify_url = get_payment_settings()["EASYPAY_NOTIFY_URL"] or (EnvKeys.WEBHOOK_URL.rstrip("/") + "/payment/easypay/notify")
                return_url = get_payment_settings()["EASYPAY_RETURN_URL"] or (EnvKeys.WEBHOOK_URL or "https://t.me/")
                try:
                    from bot.misc.services.payment import get_binance_usdt_cny_rate
                    cny_per_usdt = await get_binance_usdt_cny_rate()
                except Exception:
                    cny_per_usdt = Decimal("0")
                if cny_per_usdt <= 0:
                    await call.answer("支付宝汇率未配置，请联系客服", show_alert=True)
                    return
                cny_base = (amount_dec * cny_per_usdt).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                suffix = int.from_bytes(hashlib.sha256(order_id.encode()).digest()[:2], "big") % 90 + 10
                payable_cny = cny_base + Decimal(suffix) / Decimal(100)
                pay_url = EasyPayAPI.build_url(amount=payable_cny, order_id=order_id, notify_url=notify_url, return_url=return_url)
                await create_pending_payment("easypay", order_id, call.from_user.id, payable_cny, "CNY")
                await state.update_data(invoice_id=order_id, payment_type="easypay")
                # Generate a scannable QR so mobile users can pay without opening a second browser.
                import io, qrcode
                qr = qrcode.QRCode(box_size=10, border=4)
                qr.add_data(pay_url)
                qr.make(fit=True)
                image = qr.make_image(fill_color="black", back_color="white")
                buffer = io.BytesIO()
                image.save(buffer, format="PNG")
                buffer.seek(0)
                approx_usdt = (payable_cny / cny_per_usdt).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                default_caption = "支付宝付款：{} CNY\n到账折算：约 {} USDT\n汇率：1 USDT = {} CNY".format(format(payable_cny, ".2f"), format(approx_usdt, ".2f"), format(cny_per_usdt, "f"))
                custom_text = get_payment_settings().get("EASYPAY_CUSTOM_TEXT", "").strip()
                if custom_text:
                    from html import escape as html_escape
                    caption = html_escape(custom_text).replace("{cny_amount}", format(payable_cny, ".2f")).replace("{usdt_amount}", format(approx_usdt, ".2f")).replace("{rate}", format(cny_per_usdt, "f"))
                else:
                    caption = default_caption
                await call.message.delete()
                await call.message.answer_photo(BufferedInputFile(buffer.read(), filename=f"easypay-{order_id}.png"), caption=caption, reply_markup=payment_menu(pay_url))
            except Exception as e:
                await log_audit("easypay_invoice_fail", level="ERROR", user_id=call.from_user.id, resource_type="Payment", details=str(e))
                await call.answer(localize("payments.not_configured"), show_alert=True)

        elif call.data == "pay_stars":
            if EnvKeys.STARS_PER_VALUE > 0:
                try:
                    await send_stars_invoice(
                        bot=call.message.bot,
                        chat_id=call.from_user.id,
                        amount=int(amount_dec),
                    )
                except Exception as e:
                    await log_audit("stars_invoice_fail", level="ERROR", user_id=call.from_user.id, resource_type="Payment", details=str(e))
                    await call.answer(localize("payments.stars.create_fail", error=str(e)), show_alert=True)
                    return
                await state.clear()
            else:
                await call.answer(localize("payments.not_configured"), show_alert=True)
                return

        elif call.data == "pay_fiat":
            if not EnvKeys.TELEGRAM_PROVIDER_TOKEN:
                await call.answer(localize("payments.not_configured"), show_alert=True)
                return

            try:
                await send_fiat_invoice(
                    bot=call.message.bot,
                    chat_id=call.from_user.id,
                    amount=int(amount_dec),
                )
            except Exception as e:
                await log_audit("fiat_invoice_fail", level="ERROR", user_id=call.from_user.id, resource_type="Payment", details=str(e))
                await call.answer(localize("payments.fiat.create_fail", error=str(e)), show_alert=True)
                return
            await state.clear()

    except Exception as e:
        logger.error(f"Payment processing error: {e}")
        await state.clear()
        await call.answer(localize("errors.something_wrong"), show_alert=True)


@router.callback_query(F.data == "cancel_gomod_payment")
async def cancel_gomod_payment(call: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    invoice_id = data.get("invoice_id")
    if invoice_id and data.get("payment_type") == "gomod_cryptopay":
        # Keep the invoice payable: a user may have sent the transfer just before
        # pressing this button. Marking the provider invoice terminal would orphan
        # that on-chain payment and suppress its confirmation webhook.
        try:
            from bot.database import Database
            from bot.database.models.main import Payments
            from sqlalchemy import select as sa_select
            async with Database().session() as db:
                payment = (await db.execute(sa_select(Payments).where(Payments.provider == "gomod_cryptopay", Payments.external_id == str(invoice_id)))).scalars().first()
                if payment is not None and payment.status == "pending":
                    payment.status = "failed"
        except Exception:
            logger.exception("Failed to mark cancelled gomod payment")
    await state.clear()
    try:
        if call.message.photo:
            await call.message.edit_caption(caption=localize("payments.cancelled"), reply_markup=back("replenish_balance"))
        else:
            await call.message.edit_text(localize("payments.cancelled"), reply_markup=back("replenish_balance"))
    except Exception:
        await call.message.answer(localize("payments.cancelled"), reply_markup=back("replenish_balance"))
    await call.answer(localize("payments.cancelled"))


@router.callback_query(F.data == "check")
async def checking_payment(call: CallbackQuery, state: FSMContext):
    """
    Check CryptoPay invoice status and credit balance if paid.
    """
    user_id = call.from_user.id
    data = await state.get_data()
    payment_type = data.get("payment_type")

    if not payment_type:
        await call.answer(localize("payments.no_active_invoice"), show_alert=True)
        return

    if payment_type == "gomod_cryptopay":
        await call.answer(localize("payments.not_paid_yet"))
        return

    if payment_type == "cryptopay":
        invoice_id = data.get("invoice_id")
        if not invoice_id:
            await call.answer(localize("payments.invoice_not_found"), show_alert=True)
            await state.clear()
            return

        try:
            crypto = CryptoPayAPI()
            info = await crypto.get_invoice(invoice_id)
        except CryptoPayAPIError as e:
            await log_audit("cryptopay_check_error", level="ERROR", user_id=user_id, resource_type="Payment", details=f"[{e.code}] {e.name}")
            await call.answer(localize("payments.crypto.api_error", error=e.name), show_alert=True)
            return
        except Exception as e:
            await log_audit("cryptopay_get_fail", level="ERROR", user_id=user_id, resource_type="Payment", details=str(e))
            await call.answer(localize("payments.crypto.check_fail", error=str(e)), show_alert=True)
            return

        status = info.get("status")
        if status == "paid":
            balance_amount = Decimal(str(info.get("amount", "0"))).quantize(Decimal("0.01"))

            if balance_amount <= 0:
                await call.answer(localize("payments.unable_determine_amount"), show_alert=True)
                return

            # Use transactional payment processing
            success, error_msg = await process_payment_with_referral(
                user_id=user_id,
                amount=balance_amount,
                provider="cryptopay",
                external_id=str(invoice_id),
                referral_percent=EnvKeys.REFERRAL_PERCENT
            )

            if not success:
                if error_msg == "already_processed":
                    await call.answer(localize("payments.already_processed"), show_alert=True)
                else:
                    await call.answer(localize("errors.general_error", e=error_msg), show_alert=True)
                return

            metrics = get_metrics()
            if metrics:
                metrics.track_event("payment", user_id, {"amount": balance_amount, "provider": "cryptopay"})

            # Send a notification to the referrer
            await _notify_referrer_bonus(call.bot, user_id, balance_amount, call.from_user.first_name, call.from_user.id)

            await call.message.edit_text(
                localize("payments.topped_simple",
                         amount=balance_amount,
                         currency=EnvKeys.PAY_CURRENCY),
                reply_markup=back('profile')
            )
            await state.clear()

            safe_create_task(log_audit(
                "balance_replenish",
                user_id=user_id,
                resource_type="Payment",
                details=f"name={caller_name(call)}, amount={balance_amount} {EnvKeys.PAY_CURRENCY}, provider=cryptopay",
            ))

        elif status == "active":
            await call.answer(localize("payments.not_paid_yet"))
        else:
            await call.answer(localize("payments.expired"), show_alert=True)


@router.pre_checkout_query()
async def pre_checkout_handler(query: PreCheckoutQuery):
    """Validate the payment before Telegram processes it."""
    try:
        payload = json.loads(query.invoice_payload or "{}")
    except Exception:
        await query.answer(ok=False, error_message="Invalid payload")
        return

    amount = payload_amount(payload)
    if amount <= 0:
        await query.answer(ok=False, error_message="Invalid amount")
        return

    if amount < int(EnvKeys.MIN_AMOUNT):
        await query.answer(ok=False, error_message="Amount below minimum")
        return

    if amount > int(EnvKeys.MAX_AMOUNT):
        await query.answer(ok=False, error_message="Amount exceeds maximum")
        return

    await query.answer(ok=True)


@router.message(F.successful_payment)
async def successful_payment_handler(message: Message):
    """
    Handle successful payment:
    - XTR (Stars): total_amount is ⭐. take CURRENCY from payload (amount) or convert ⭐ → CURRENCY.
    - Fiat: total_amount is minor units; divide by 100 (or 1 for JPY/KRW).
    """
    sp: SuccessfulPayment = message.successful_payment
    user_id = message.from_user.id

    payload = {}
    try:
        if sp.invoice_payload:
            payload = json.loads(sp.invoice_payload)
    except Exception:
        payload = {}

    amount = payload_amount(payload)

    if amount <= 0:
        if sp.currency == "XTR":
            # Stars, no usable payload: reverse the conversion as a last resort.
            amount = int(
                (Decimal(int(sp.total_amount)) / Decimal(str(EnvKeys.STARS_PER_VALUE)))
                .to_integral_value(rounding=ROUND_HALF_UP)
            )
        else:
            # Fiat: total_amount is exact in minor units, so this is lossless.
            currency = sp.currency.upper()
            multiplier = _minor_units_for(currency)
            amount = int(Decimal(sp.total_amount) / Decimal(multiplier))

    if amount <= 0:
        await message.answer(localize("payments.unable_determine_amount"), reply_markup=close())
        return

    # Idempotence
    provider = "telegram" if sp.currency != "XTR" else "stars"
    external_id = sp.telegram_payment_charge_id or sp.provider_payment_charge_id
    if not external_id:
        digest = hashlib.sha256(
            f"{provider}|{user_id}|{sp.currency}|{sp.total_amount}|{sp.invoice_payload or ''}".encode()
        ).hexdigest()
        external_id = f"{provider}:fallback:{digest[:32]}"
        logger.warning(
            "successful_payment without a charge id for user %s (%s %s); "
            "falling back to a derived idempotency key %s",
            user_id, sp.total_amount, sp.currency, external_id,
        )

    success, error_msg = await process_payment_with_referral(
        user_id=user_id,
        amount=Decimal(amount),
        provider=provider,
        external_id=external_id,
        referral_percent=EnvKeys.REFERRAL_PERCENT
    )

    if not success:
        if error_msg == "already_processed":
            await message.answer(localize("payments.already_processed"), reply_markup=close())
        else:
            await message.answer(localize("payments.processing_error"), reply_markup=close())
        return

    # Sending notification to referrer
    await _notify_referrer_bonus(message.bot, user_id, amount, message.from_user.first_name, message.from_user.id)

    metrics = get_metrics()
    if metrics:
        metrics.track_event("payment", user_id, {"amount": amount, "provider": provider})

    suffix = localize("payments.success_suffix.stars") if sp.currency == "XTR" else localize(
        "payments.success_suffix.tg")
    await message.answer(
        localize('payments.topped_with_suffix', amount=amount, suffix=suffix, currency=EnvKeys.PAY_CURRENCY),
        reply_markup=back('profile')
    )

    safe_create_task(log_audit(
        "balance_replenish",
        user_id=user_id,
        resource_type="Payment",
        details=f"name={caller_name(message)}, amount={amount} {EnvKeys.PAY_CURRENCY}, provider={suffix}",
    ))


@router.callback_query(F.data == "buy_item")
async def buy_item_callback_handler(call: CallbackQuery, state: FSMContext):
    """Processing the purchase of goods with full transactional security."""
    try:
        # Get item name from state (stored when viewing item info)
        data = await state.get_data()
        raw_item_name = data.get('csrf_item')

        if not raw_item_name:
            await call.answer(localize("middleware.security.invalid_csrf"), show_alert=True)
            return

        metrics = get_metrics()

        # Validation via Pydantic
        purchase_request = ItemPurchaseRequest(
            item_name=raw_item_name,
            user_id=call.from_user.id
        )

        # Additional check for SQL injection
        if not is_safe_item_name(purchase_request.item_name):
            await call.answer(
                localize("errors.invalid_item_name"),
                show_alert=True
            )
            await log_audit("suspicious_item_name", level="WARNING", user_id=call.from_user.id, resource_type="Item", details=raw_item_name)
            return

        # User_id validation
        try:
            user_id = validate_telegram_id(call.from_user.id)
        except ValueError:
            await call.answer(localize("errors.invalid_user"), show_alert=True)
            return

        # Show the processing indicator
        await call.answer(localize("shop.purchase.processing"))

        # Get promo code from state if applied
        promo_code = data.get('applied_promo')

        # Execute a transactional purchase
        success, message, purchase_data = await buy_item_transaction(
            user_id,
            purchase_request.item_name,
            promo_code=promo_code,
        )

        if not success:
            # Error handling
            error_messages = {
                "user_not_found": "shop.purchase.fail.user_not_found",
                "item_not_found": "shop.item.not_found",
                "insufficient_funds": "shop.insufficient_funds",
                "out_of_stock": "shop.out_of_stock",
                "promo_invalid": "promo.not_found",
                "promo_expired": "promo.expired",
                "promo_max_uses": "promo.max_uses_reached",
                "promo_already_used": "promo.already_used",
                "promo_wrong_item": "promo.wrong_item",
                "promo_wrong_category": "promo.wrong_category",
            }

            error_text = localize(
                error_messages.get(message, "shop.purchase.fail.general"),
                message=message
            )

            await call.message.edit_text(
                error_text,
                reply_markup=back('back_to_item')
            )

            if message not in error_messages:
                await log_audit("purchase_error", level="ERROR", user_id=user_id, resource_type="Item", resource_id=purchase_request.item_name, details=message)
            return

        # Successful purchase - sanitize the output

        if metrics:
            metrics.track_event("purchase", call.from_user.id, {
                "item": purchase_request.item_name,
                "price": purchase_data['price']
            })
            metrics.track_conversion("purchase_funnel", "purchase", call.from_user.id)

        # Escaped, never "sanitized": a delivered value is data the buyer copies
        # verbatim, so a key that happens to contain <b> must show as <b>.
        safe_value = esc(purchase_data['value'])
        username = esc(call.from_user.username or call.from_user.first_name)

        # The promo was consumed by this purchase
        await state.update_data(applied_promo=None)

        from bot.keyboards.inline import simple_buttons
        buttons = [
            (f"📦 {purchase_data['item_name']}", f"bought-item:{purchase_data['bought_id']}:back_to_item"),
            (localize("btn.back"), "back_to_item"),
        ]

        await call.message.edit_text(
            localize(
                'shop.purchase.receipt',
                item_name=esc(purchase_data['item_name']),
                price=purchase_data['price'],
                unique_id=purchase_data['unique_id'],
                datetime=purchase_data['bought_datetime'],
                username=username,
                user_id=call.from_user.id,
                value=safe_value,
                currency=EnvKeys.PAY_CURRENCY,
            ),
            parse_mode='HTML',
            reply_markup=simple_buttons(buttons),
        )

        safe_create_task(log_audit(
            "purchase",
            user_id=user_id,
            resource_type="Item",
            resource_id=purchase_request.item_name[:100],
            details=(
                f"name={caller_name(call)[:50]}, "
                f"price={purchase_data['price']} {EnvKeys.PAY_CURRENCY}, "
                f"unique_id={purchase_data['unique_id']}"
            ),
        ))

    except Exception as e:
        logger.error(f"Critical error in purchase handler: {e}")
        await call.answer(
            localize("errors.something_wrong"),
            show_alert=True
        )

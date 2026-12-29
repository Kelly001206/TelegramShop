from __future__ import annotations
from functools import lru_cache
from html import escape as _html_escape
from typing import Any

from bot.misc import EnvKeys
from .strings import TRANSLATIONS, DEFAULT_LOCALE
from bot.logger_mesh import logger


def esc(value: Any) -> str:
    """Escape a value for interpolation into a message."""
    return _html_escape("" if value is None else str(value), quote=False)


@lru_cache(maxsize=1)
def get_locale() -> str:
    loc = EnvKeys.BOT_LOCALE.lower().strip()
    return loc if loc in TRANSLATIONS else DEFAULT_LOCALE


ZH_OVERRIDES = {
    "btn.shop": "🛍 商品商城", "btn.search": "🔎 搜索商品", "btn.rules": "📜 商店规则",
    "btn.profile": "👤 个人中心", "btn.support": "🎧 联系客服", "btn.channel": "📢 官方频道",
    "btn.admin_menu": "⚙ 管理员菜单", "btn.back": "🔙 返回", "btn.to_menu": "🏠 返回首页",
    "btn.close": "❌ 关闭", "btn.buy": "🛒 立即购买", "btn.yes": "✅ 确认", "btn.no": "❌ 取消",
    "btn.pay": "💳 立即支付", "btn.check_payment": "🔄 检查支付状态", "btn.replenish": "💰 余额充值",
    "btn.referral": "👥 邀请返利", "btn.purchased": "📦 我的订单", "menu.title": "🤖 欢迎来到 AI 账号商城",
    "profile.referral_id": "🔗 <b>邀请码</b>：<code>{id}</code>", "profile.id": "🆔 <b>用户 ID</b>：<code>{id}</code>",
    "profile.balance": "💰 <b>账户余额</b>：<code>{amount}</code> {currency}",
    "profile.purchased_count": "📦 <b>购买订单</b>：{count} 笔", "referral.title": "👥 邀请返利",
    "admin.menu.main": "⚙ 管理员控制台", "admin.menu.shop": "📊 商店管理", "admin.menu.goods": "🛍 商品管理",
    "admin.menu.categories": "📂 分类管理", "admin.menu.users": "👥 用户管理", "admin.menu.broadcast": "📣 群发消息",
    "admin.menu.roles": "🔐 权限管理", "admin.shop.menu.statistics": "📈 数据统计",
    "admin.shop.menu.logs": "📋 操作日志", "admin.categories.add": "➕ 添加分类",
    "admin.goods.add_position": "➕ 添加商品", "admin.goods.add_item": "➕ 添加卡密库存",
    "admin.goods.menu": "🛍 商品管理", "admin.users.prompt_enter_id": "请输入用户 ID：",
    "admin.broadcast.prompt": "请输入要群发的内容：",
    # Storefront and search flow
    "shop.categories.title": "🛍 商品分类",
    "shop.goods.choose": "🛍 请选择商品",
    "shop.search.prompt": "🔎 请输入商品名称或关键词：",
    "shop.search.too_short": "搜索词需为 2 至 64 个字符，请重新输入：",
    "shop.search.results": "🔎 搜索“{query}”｜找到 {count} 件商品",
    "shop.search.empty": "🔎 没有找到与“{query}”相关的商品。请更换关键词再试。",
    "shop.item.not_found": "商品不存在或已下架。",
    "shop.item.title": "🛍 {name}",
    "shop.item.description": "商品说明：{description}",
    "shop.item.price": "价格：{amount} {currency}",
    "shop.item.quantity_unlimited": "库存：不限量",
    "shop.item.quantity_left": "库存：{count} 件",
    "shop.item.price_discounted": "💰 <b>价格</b>：<s>{original}</s> <b>{discounted}</b> {currency}（优惠码：{code}）",
    "shop.item.price_sale": "🔥 <b>价格</b>：<s>{original}</s> <b>{sale}</b> {currency}（优惠 {percent}%）",
    "shop.insufficient_funds": "❌ 余额不足，请先充值。",
    "shop.out_of_stock": "❌ 商品暂时缺货。",
    "shop.purchase.success": "✅ 购买成功！\n<b>余额</b>：<i>{balance}</i> {currency}\n\n{value}",
    "shop.purchase.processing": "⏳ 正在处理购买，请稍候…",
    "shop.purchase.fail.user_not_found": "❌ 未找到用户信息，请重新发送 /start。",
    "shop.purchase.fail.general": "❌ 购买失败：{message}",
    "purchases.title": "📦 我的订单 / 已购商品",
    "purchases.pagination.invalid": "订单分页参数无效，请返回后重试。",
    "errors.not_subscribed": "请先关注频道，再点击验证。",
    "errors.something_wrong": "❌ 操作未完成，请稍后重试。",
    "errors.pagination_invalid": "分页参数无效，请返回后重试。",
    "errors.invalid_data": "❌ 输入内容无效，请检查后重试。",
    "errors.id_should_be_number": "❌ ID 必须是数字。",
    "errors.general_error": "❌ 操作失败：{e}",
    "errors.invalid_item_name": "❌ 商品名称无效。",
    "errors.invalid_user": "❌ 用户信息无效。",
    "btn.check": "🔄 检查",
    "btn.check_subscription": "🔄 检查关注状态",
    "btn.pay.crypto": "💳 CryptoPay",
    "btn.pay.stars": "⭐ Telegram Stars",
    "btn.pay.tg": "💳 Telegram 支付",
    "btn.apply_promo": "🎟 使用优惠码",
    "btn.remove_promo": "🗑 移除优惠码",
    "btn.add_to_cart": "🛒 加入购物车",
    "btn.cart_checkout": "✅ 结算",
    "btn.cart_clear": "🗑 清空购物车",
    "btn.notify_stock": "🔔 到货提醒",
    "btn.notify_stock_off": "🔕 取消到货提醒",
    "btn.operation_history": "📜 余额记录",
    "btn.leave_review": "✍️ 评价商品",
    "btn.view_reviews": "⭐ 查看评价（{count}）",
    "btn.skip_review_text": "跳过评价内容",
    "btn.redeem_promo": "🎟 兑换优惠码",
    # Remaining Russian base catalogue entries shown in customer/admin flows
    "btn.admin.view_profile": "👁 查看用户资料", "btn.admin.promote": "⬆️ 设为管理员", "btn.admin.demote": "⬇️ 移除管理员", "btn.admin.replenish_user": "💰 为用户充值", "btn.admin.deduct_user": "💸 扣除用户余额", "btn.admin.block": "🚫 封禁用户", "btn.admin.unblock": "✅ 解封用户",
    "profile.caption": "👤 <b>个人中心</b> — <a href='tg://user?id={id}'>{name}</a>", "rules.not_set": "📜 商店规则暂未设置。", "subscribe.prompt": "请先关注官方频道，再开始使用商城。", "subscribe.open_channel": "打开频道",
    "profile.total_topup": "💳 <b>累计充值</b>：<code>{amount}</code> {currency}", "profile.registration_date": "🕒 <b>注册时间</b>：<code>{dt}</code>",
    "referral.link": "🔗 邀请链接：https://t.me/{bot_username}?start={user_id}", "referral.count": "已邀请：{count} 人", "referral.description": "🎁 邀请好友使用商城，好友充值后你可获得充值金额的 {percent}% 返利。",
    "btn.view_referrals": "👥 我的邀请用户", "btn.view_earnings": "💰 返利记录", "btn.back_to_referral": "🔙 返回邀请返利",
    "referrals.list.title": "👥 邀请用户：", "referrals.list.empty": "你还没有邀请用户。", "referrals.item.format": "用户 ID：{telegram_id}｜累计返利：{total_earned} {currency}",
    "referral.earnings.title": "💰 来自用户 <code>{telegram_id}</code>（<a href='tg://user?id={telegram_id}'>{name}</a>）的返利：", "referral.earnings.empty": "用户 <code>{id}</code>（<a href='tg://user?id={id}'>{name}</a>）暂无返利记录。", "referral.earning.format": "{amount} {currency}｜{date}｜原充值 {original_amount} {currency}",
    "referral.item.info": "💰 返利记录：<code>{id}</code>\n👤 邀请用户：<code>{telegram_id}</code>（<a href='tg://user?id={telegram_id}'>{name}</a>）\n💵 返利金额：{amount} {currency}\n🕒 时间：<code>{date}</code>\n充值金额：{original_amount} {currency}",
    "all.earnings.title": "💰 全部邀请返利记录：", "all.earnings.empty": "暂无邀请返利记录。", "all.earning.format": "{amount} {currency}｜用户 ID：{referral_id}｜{date}",
    "referrals.stats.template": "📊 邀请返利统计：\n\n👥 有效邀请：{active_count} 人\n💰 累计返利：{total_earned} {currency}\n📈 邀请用户累计充值：{total_original} {currency}\n🧾 返利笔数：{earnings_count}",
    "admin.menu.rights": "权限不足", "admin.roles.list_title": "🔐 管理员角色：", "admin.roles.create": "➕ 创建角色", "admin.roles.edit": "✏️ 编辑角色", "admin.roles.delete": "🗑 删除角色", "admin.roles.detail": "🔐 <b>角色</b>：{name}\n📋 权限：{perms}\n👥 用户数：{users}", "admin.roles.prompt_name": "请输入角色名称（最多 64 个字符）：", "admin.roles.name_invalid": "⚠️ 角色名称无效，不能为空且不能超过 64 个字符。", "admin.roles.name_exists": "❌ 该角色名称已存在。", "admin.roles.select_perms": "请选择角色“{name}”的权限：", "admin.roles.confirm": "✅ 确认", "admin.roles.created": "✅ 角色“{name}”已创建。", "admin.roles.updated": "✅ 角色“{name}”已更新。", "admin.roles.deleted": "✅ 角色已删除。", "admin.roles.delete_confirm": "确定删除角色“{name}”吗？", "admin.roles.delete_fail": "❌ 删除失败：{error}", "admin.roles.perm_denied": "⚠️ 你没有执行此操作的权限。", "admin.roles.assign_prompt": "请选择分配给用户 {id} 的角色：", "admin.roles.assigned": "✅ 已将角色 {role} 分配给 {name}。", "admin.roles.assigned_notify": "ℹ️ 你已获得角色：{role}", "admin.roles.edit_name_prompt": "请输入新的角色名称，或发送 /skip 保留当前名称：", "btn.admin.assign_role": "🔐 分配角色",
    "admin.users.invalid_id": "⚠️ 请输入有效的数字用户 ID。", "admin.users.profile_unavailable": "❌ 用户资料不可用。", "admin.users.not_found": "❌ 未找到该用户。", "admin.users.cannot_change_owner": "不能修改所有者角色。", "admin.users.referrals": "👥 <b>邀请用户</b>：{count} 人", "admin.users.btn.view_referrals": "👥 查看邀请用户", "admin.users.btn.view_earnings": "💰 查看返利", "admin.users.role": "🔐 <b>角色</b>：{role}", "admin.users.set_admin.success": "✅ 已将 {name} 设为管理员。", "admin.users.set_admin.notify": "✅ 你已获得 Bot 管理员权限。", "admin.users.remove_admin.success": "✅ 已移除 {name} 的管理员权限。", "admin.users.remove_admin.notify": "ℹ️ 你的 Bot 管理员权限已被移除。", "admin.users.balance.topped": "✅ 已为 {name} 充值 {amount} {currency}。", "admin.users.balance.topped.notify": "✅ 你的余额已增加 {amount} {currency}。", "admin.users.balance.deducted": "✅ 已从 {name} 余额扣除 {amount} {currency}。", "admin.users.balance.deducted.notify": "ℹ️ 你的余额已扣除 {amount} {currency}。", "admin.users.balance.insufficient": "❌ 余额不足。当前余额：{balance} {currency}", "admin.users.blocked.success": "🚫 已封禁用户 {name}。", "admin.users.unblocked.success": "✅ 已解封用户 {name}。", "admin.users.cannot_block_owner": "❌ 不能封禁所有者。", "admin.users.status.blocked": "🚫 <b>状态</b>：已封禁",
    "admin.shop.menu.title": "⚙️ 商店管理", "admin.shop.menu.users": "👤 用户列表", "admin.shop.menu.search_bought": "🔎 搜索购买记录", "admin.categories.menu.title": "⚙️ 分类管理", "admin.categories.rename": "✏️ 重命名分类", "admin.categories.delete": "🗑 删除分类", "admin.categories.prompt.add": "请输入新分类名称：", "admin.categories.prompt.delete": "请输入要删除的分类名称：", "admin.categories.prompt.rename.old": "请输入要重命名的当前分类名称：", "admin.categories.prompt.rename.new": "请输入分类的新名称：", "admin.categories.add.exist": "❌ 分类已存在，未重复创建。", "admin.categories.add.success": "✅ 分类已创建。", "admin.categories.delete.not_found": "❌ 未找到该分类。", "admin.categories.delete.success": "✅ 分类已删除。", "admin.categories.rename.not_found": "❌ 未找到需要重命名的分类。", "admin.categories.rename.exist": "❌ 新分类名称已存在。", "admin.categories.rename.success": "✅ 分类“{old}”已改名为“{new}”。",
    "admin.goods.update_position": "✏️ 编辑商品", "admin.goods.delete_position": "🗑 删除商品", "admin.goods.show_items": "📦 查看库存卡密", "admin.goods.add.prompt.name": "请输入商品名称：", "admin.goods.add.name.exists": "❌ 商品名称已存在。", "admin.goods.add.name.invalid": "⚠️ 商品名称无效（1 至 100 个字符）。", "admin.goods.add.prompt.description": "请输入商品说明：", "admin.goods.add.prompt.price": "请输入商品价格（{currency}）：", "admin.goods.add.price.invalid": "⚠️ 价格格式无效，请输入数字。", "admin.goods.add.prompt.category": "请输入该商品所属分类：", "admin.goods.add.category.not_found": "❌ 未找到指定分类。", "admin.goods.add.infinity.question": "是否设置为不限量商品？每次购买都会发放相同内容。", "admin.goods.add.values.prompt_multi": "请逐条发送商品库存内容。\n输入完成后，点击“添加以上库存”。", "admin.goods.add.values.added": "✅ 已添加库存：{value}（{count} 件）", "admin.goods.add.result.created": "✅ 商品已创建。", "admin.goods.add.result.added": "📦 新增库存：<b>{n}</b>", "admin.goods.add.result.skipped_db_dup": "↩️ 跳过数据库中已有的重复内容：<b>{n}</b>", "admin.goods.add.result.skipped_batch_dup": "🔁 跳过本批次重复内容：<b>{n}</b>", "admin.goods.add.result.skipped_invalid": "🚫 跳过空值或无效内容：<b>{n}</b>", "admin.goods.add.single.prompt_value": "请输入一条商品库存内容：", "admin.goods.add.single.empty": "⚠️ 内容不能为空。", "admin.goods.add.single.created": "✅ 商品和库存内容已创建。", "btn.add_values_finish": "添加以上库存", "admin.goods.position.not_found": "❌ 未找到该商品。", "admin.goods.list_in_position.empty": "ℹ️ 该商品暂无库存。", "admin.goods.list_in_position.title": "商品库存：", "admin.goods.item.invalid": "商品信息无效。", "admin.goods.item.invalid_id": "商品 ID 无效。", "admin.goods.item.not_found": "未找到该商品。", "admin.goods.prompt.enter_item_name": "请输入商品名称：", "admin.goods.menu.title": "⚙️ 商品管理", "admin.goods.sale_manage": "🔥 管理限时折扣",
    "admin.sale.prompt.name": "请输入要设置折扣的商品名称：", "admin.sale.not_found": "❌ 未找到该商品。", "admin.sale.current.active": "ℹ️ 当前折扣：<b>{percent}%</b>，结束时间：<b>{until}</b>（UTC）。", "admin.sale.current.none": "ℹ️ 该商品当前没有折扣。", "admin.sale.prompt.percent": "请输入折扣百分比（1 至 100）。\n发送 <b>0</b> 可取消折扣。", "admin.sale.percent.invalid": "⚠️ 折扣比例无效，请输入 0 至 100 的整数。", "admin.sale.disabled": "✅ 商品“{name}”的折扣已取消。", "admin.sale.prompt.days": "折扣持续几天？请输入正整数（例如 3）。", "admin.sale.days.invalid": "⚠️ 天数无效，请输入大于 0 的整数。", "admin.sale.success": "✅ 商品“{name}”已设置 {percent}% 折扣，截止 <b>{until}</b>（UTC）。",
    "admin.goods.update.amount.prompt.name": "请输入要补充库存的商品名称：", "admin.goods.update.amount.not_exists": "❌ 未找到该商品。", "admin.goods.update.amount.infinity_forbidden": "❌ 不限量商品不能添加独立库存。", "admin.goods.update.values.result.title": "✅ 库存添加完成", "admin.goods.update.position.invalid": "商品不存在。", "admin.goods.update.position.exists": "该商品名称已存在。", "admin.goods.update.prompt.name": "请输入商品名称：", "admin.goods.update.not_exists": "❌ 未找到该商品。", "admin.goods.update.prompt.new_name": "请输入商品新名称：", "admin.goods.update.prompt.description": "请输入商品说明：", "admin.goods.update.infinity.make.question": "要将此商品改为不限量吗？", "admin.goods.update.infinity.deny.question": "要取消此商品的不限量设置吗？", "admin.goods.update.success": "✅ 商品信息已更新。", "admin.goods.delete.prompt.name": "请输入要删除的商品名称：", "admin.goods.delete.position.not_found": "❌ 未找到该商品。", "admin.goods.delete.position.success": "✅ 商品已删除。", "admin.goods.item.delete.button": "🗑 删除库存项", "admin.goods.item.already_deleted_or_missing": "库存项已删除或不存在。", "admin.goods.item.deleted": "✅ 库存项已删除。",
    "admin.goods.item.info.position": "商品：{name}", "admin.goods.item.info.price": "价格：{price} {currency}", "admin.goods.item.info.id": "库存 ID：{id}", "admin.goods.item.info.value": "库存内容：{value}", "admin.shop.logs.caption": "📋 管理操作记录", "admin.shop.logs.empty": "暂无操作记录。", "admin.shop.logs.too_large": "记录过多，请缩小查询范围。", "shop.group.new_upload": "新批次", "shop.group.item": "商品", "shop.group.count": "数量", "admin.shop.stats.roles_header": "角色统计：", "admin.shop.users.title": "👥 用户管理", "admin.shop.bought.prompt_id": "请输入要查询的用户 ID：", "admin.shop.bought.not_found": "未找到该用户的购买记录。",
    "broadcast.prompt": "请输入要发送给用户的公告内容：", "broadcast.creating": "正在准备发送…", "broadcast.progress": "发送进度：{sent}/{total}", "broadcast.done": "✅ 公告发送完成。成功：{sent}，失败：{failed}", "broadcast.cancel": "公告发送已取消。", "broadcast.warning": "即将向 {count} 位用户发送公告，确定继续吗？", "broadcast.already_running": "当前已有群发任务运行中。", "broadcast.btn.cancel": "取消群发",
    "payments.replenish_prompt": "请输入充值金额（{currency}）：", "payments.replenish_invalid": "充值金额无效，请重新输入。", "payments.deduct_prompt": "请输入要扣除的金额：", "payments.deduct_invalid": "金额无效，请重新输入。", "payments.method_choose": "请选择支付方式：", "payments.not_configured": "充值支付方式尚未配置，请联系客服。", "payments.session_expired": "支付会话已过期，请重新发起充值。", "payments.crypto.create_fail": "创建 CryptoPay 账单失败。", "payments.crypto.api_error": "CryptoPay 接口暂时不可用。", "payments.crypto.check_fail": "暂时无法确认支付状态，请稍后重试。", "payments.stars.create_fail": "创建 Telegram Stars 账单失败。", "payments.fiat.create_fail": "创建支付账单失败。", "payments.no_active_invoice": "当前没有待支付账单。", "payments.invoice_not_found": "未找到该账单。", "payments.not_paid_yet": "尚未收到支付，请完成支付后再检查。", "payments.expired": "支付账单已过期，请重新充值。", "payments.invoice.summary": "充值金额：{amount} {currency}", "payments.unable_determine_amount": "❌ 无法确认支付金额。", "payments.topped_simple": "✅ 已成功充值 {amount} {currency}。", "payments.topped_with_suffix": "✅ 已成功充值 {amount} {currency}（{suffix}）。", "payments.success_suffix.stars": "Telegram Stars", "payments.success_suffix.tg": "Telegram 支付", "payments.referral.bonus": "✅ 你收到来自邀请用户 <a href='tg://user?id={id}'>{name}</a> 的返利：{amount} {currency}", "payments.invoice.title.topup": "账户余额充值", "payments.invoice.desc.topup.stars": "通过 Telegram Stars 充值 {amount} {currency}", "payments.invoice.desc.topup.fiat": "通过 Telegram 支付方式充值", "payments.invoice.label.fiat": "充值 {amount} {currency}", "payments.invoice.label.stars": "{stars} ⭐", "payments.already_processed": "该笔支付已处理 ✅", "payments.processing_error": "支付处理失败，请稍后重试。",
    "purchases.item.not_found": "未找到该订单。", "purchases.item.name": "<b>🧾 商品</b>：<code>{name}</code>", "purchases.item.price": "<b>💰 价格</b>：<code>{amount}</code> {currency}", "purchases.item.datetime": "<b>🕒 购买时间</b>：<code>{dt}</code>", "purchases.item.unique_id": "<b>🧾 订单编号</b>：<code>{uid}</code>", "purchases.item.value": "<b>🔑 发货内容</b>：\n<code>{value}</code>", "purchases.item.buyer": "<b>买家</b>：<code>{buyer}</code>",
    "middleware.ban": "⏳ 你暂时受到限制，请等待 {time} 秒。", "middleware.above_limits": "⚠️ 操作过于频繁，请稍后再试。", "middleware.waiting": "⏳ 请等待 {time} 秒后再继续。", "middleware.security.session_outdated": "⚠️ 会话已过期，请重新开始。", "middleware.security.invalid_data": "❌ 输入内容无效。", "middleware.security.blocked": "❌ 账号访问已受限。", "middleware.security.not_admin": "⛔ 权限不足。", "middleware.security.invalid_csrf": "⚠️ 会话已过期，请刷新后重试。", "maintenance.active": "🔧 商城维护中，请稍后再试。", "admin.menu.maintenance_on": "🔧 维护模式：开启", "admin.menu.maintenance_off": "🔧 维护模式：关闭", "admin.maintenance.enabled": "✅ 维护模式已开启。", "admin.maintenance.disabled": "✅ 维护模式已关闭。",
    "admin.menu.promo": "🎟 优惠码管理", "admin.promo.title": "🎟 <b>优惠码管理</b>", "admin.promo.create": "➕ 创建优惠码", "admin.promo.list_empty": "暂无优惠码。", "admin.promo.prompt.code": "请输入优惠码（最多 50 个字符）：", "admin.promo.prompt.type": "请选择优惠类型：", "admin.promo.type.percent": "📊 百分比折扣（%）", "admin.promo.type.fixed": "💰 固定金额折扣", "admin.promo.prompt.value": "请输入优惠额度（{type}）：", "admin.promo.prompt.max_uses": "请输入最大使用次数（0 表示不限）：", "admin.promo.prompt.expires": "请输入失效日期（YYYY-MM-DD），输入 0 表示永久有效：", "admin.promo.prompt.binding": "此优惠码绑定到分类或商品吗？\n\n请输入分类名、商品名，或输入 0 表示不绑定。", "admin.promo.created": "✅ 优惠码 <code>{code}</code> 已创建！", "admin.promo.code_exists": "❌ 该优惠码已存在。", "admin.promo.invalid_code": "❌ 优惠码只能包含字母、数字和连字符，最多 50 个字符。", "admin.promo.deleted": "✅ 优惠码已删除。", "admin.promo.toggled_on": "✅ 优惠码已启用。", "admin.promo.toggled_off": "⛔ 优惠码已停用。", "admin.promo.btn.activate": "✅ 启用", "admin.promo.btn.deactivate": "⛔ 停用", "admin.promo.btn.delete": "🗑 删除", "admin.promo.detail": "🎟 <b>优惠码</b>：<code>{code}</code>\n📊 类型：{discount_type}\n💰 优惠：{discount_value}\n🔗 适用范围：{binding}\n🔢 已使用：{current_uses}/{max_uses}\n📅 失效时间：{expires_at}\n✅ 启用状态：{is_active}", "admin.promo.confirm_delete": "确定删除优惠码 <code>{code}</code> 吗？", "admin.promo.invalid_value": "❌ 优惠额度无效，请重试。", "admin.promo.invalid_date": "❌ 日期格式无效，请使用 YYYY-MM-DD。",
    "promo.not_found": "❌ 未找到该优惠码。", "promo.inactive": "❌ 优惠码未启用。", "promo.expired": "❌ 优惠码已过期。", "promo.max_uses_reached": "❌ 优惠码已达到使用上限。", "promo.already_used": "❌ 你已使用过该优惠码。", "promo.wrong_item": "❌ 该优惠码不适用于此商品。", "promo.wrong_category": "❌ 该优惠码不适用于此分类。", "promo.applied": "✅ 优惠码 <code>{code}</code> 已使用，优惠 {discount}。", "promo.enter_code": "请输入商品优惠码：", "promo.removed": "优惠码已移除。", "promo.not_balance_type": "❌ 该优惠码不能用于余额充值。", "promo.enter_redeem_code": "请输入要兑换的优惠码：", "promo.balance_redeemed": "✅ 优惠码 <code>{code}</code> 已兑换，余额增加 {amount} {currency}。", "admin.promo.type.balance": "💰 余额充值码", "admin.promo.prompt.binding_type": "选择优惠码适用范围：", "admin.promo.binding.category": "商品分类", "admin.promo.binding.item": "商品", "admin.promo.binding.none": "不限制范围", "admin.promo.binding.on_category": "分类“{name}”", "admin.promo.binding.on_item": "商品“{name}”", "admin.promo.binding.dangling": "⚠️ 关联对象已删除，此优惠码当前无适用范围。", "admin.promo.prompt.category_name": "请输入分类名称：", "admin.promo.prompt.item_name": "请输入商品名称：", "admin.promo.category_not_found": "❌ 未找到该分类。", "admin.promo.item_not_found": "❌ 未找到该商品。",
    "admin.shop.stats.template": "📊 商城数据统计\n━━━━━━━━━━━━\n<b>用户</b>\n24 小时新增：{today_users}\n用户总数：{users}\n购买用户：{buyers}\n已封禁：{blocked}\n\n<b>交易</b>\n24 小时销售额：{today_orders} {currency}（{today_sold_count} 件）\n累计销售额：{all_orders} {currency}\n平均订单金额：{avg_order} {currency}\n24 小时充值：{today_topups} {currency}\n账户余额合计：{system_balance} {currency}\n累计充值：{all_topups} {currency}\n\n<b>商品</b>\n库存：{items} 件\n商品：{goods} 件\n分类：{categories} 个\n累计售出：{sold_count} 件",
    "shop.purchase.receipt": "✅ 订单购买成功！\n━━━━━━━━━━━━\n🧾 商品：{item_name}\n💰 价格：{price} {currency}\n📦 数量：1 件\n🔖 订单号：{unique_id}\n🕒 时间：{datetime}\n💳 合计：{price} {currency}\n👤 买家：@{username}（{user_id}）\n━━━━━━━━━━━━\n🔑 发货内容：\n<code>{value}</code>",
    "errors.channel.telegram_not_found": "无法向频道 @{channel} 发布消息。请将 Bot 添加为频道管理员，并授予发布消息权限。",
    "errors.channel.telegram_forbidden_error": "找不到频道，请检查频道用户名 @{channel}。",
    "errors.channel.telegram_bad_request": "向频道发送消息失败：{e}",
    "review.disabled": "商品评价功能当前未启用。", "btn.cart": "🛒 购物车（{count}）", "btn.cart_empty": "🛒 购物车", "btn.cart_remove_item": "❌ {name}", "btn.cart_remove_promo": "🎟 移除优惠码 {code}", "btn.cart_receipt_all": "📋 全部订单", "cart.title": "🛒 <b>购物车</b>", "cart.empty": "购物车为空。", "cart.item": "• {name} ×{qty} — {price} {currency}", "cart.item_sale": "🔥 <b>{name}</b> ×{qty} — <s>{original}</s> {price} {currency}", "cart.item_promo": "🎟 <b>{name}</b> ×{qty} — <s>{original}</s> {price} {currency}（{code}）", "cart.item_promo_invalid": "⚠️ <b>{name}</b> ×{qty} — {price} {currency}\n优惠码 {code} 不适用于此商品。", "cart.item_promo_elsewhere": "• {name} ×{qty} — {price} {currency}\n优惠码 {code} 已在其他商品上计算。", "cart.total": "\n💰 <b>合计</b>：{total} {currency}", "cart.added": "✅ 已将 {name} 加入购物车。", "cart.full": "❌ 购物车已满（最多 10 件商品）。", "cart.qty_max": "❌ 单种商品最多购买 {max} 件。", "cart.out_of_stock": "库存不足，请减少购买数量后重试。", "cart.price_changed": "购物车中的价格已变化，请重新打开购物车并确认新价格。", "cart.item_not_found": "❌ 未找到该商品。", "cart.removed": "✅ 商品已从购物车移除。", "cart.cleared": "✅ 购物车已清空。", "cart.checkout_confirm": "确认购买 {count} 件商品，共 {total} {currency}？", "cart.checkout_success": "✅ 订单已完成！已购买 {count} 件。\n\n💰 余额：{balance} {currency}", "cart.checkout_receipt": "✅ 订单已完成！\n共 {count} 件\n合计：{total} {currency}\n买家：@{username}（{user_id}）\n时间：{datetime}\n点击商品查看发货内容：", "cart.checkout_fail": "❌ 结算失败：{reason}", "cart.items_unavailable": "部分商品已不可购买，已从购物车移除。",
    "stock.subscribed": "🔔 已开启到货提醒。", "stock.unsubscribed": "🔕 已取消到货提醒。", "stock.back_in_stock": "🔔 商品 <b>{name}</b> 已补货。", "history.title": "📋 <b>余额与订单记录</b>", "history.empty": "暂无记录。", "history.topup": "💰 充值：+{amount} {currency}", "history.purchase": "🛒 购买：{amount} {currency}", "history.referral": "👥 邀请返利：+{amount} {currency}", "history.date": "📅 {date}",
    "review.prompt_rating": "请为商品 <b>{name}</b> 评分（1 至 5 星）：", "review.prompt_text": "请输入评价内容（最多 500 字），或点击“跳过”：", "review.created": "✅ 感谢你的评价！", "review.already_exists": "你已评价过该商品。", "review.not_purchased": "购买该商品后才能评价。", "review.avg_rating": "⭐ 评分：{rating}/5（{count} 条评价）", "review.item": "⭐ {rating}/5 — {text}", "review.item_no_text": "⭐ {rating}/5", "review.list_title": "📝 <b>{name} 的商品评价</b>", "review.list_empty": "暂无商品评价。",
    "admin.goods.import_stock": "📥 导入 Excel / 文本库存",
    "admin.goods.import.prompt_name": "请输入要导入库存的商品名称：",
    "admin.goods.import.prompt_file": "请上传 .xlsx、.csv 或 .txt 文件。Excel 模板第一列填写账号/卡密，每行一条。",
    "admin.goods.import.invalid_file": "文件为空或格式不支持。请使用 .xlsx、.csv、.txt，并确保每行一条账号/卡密。",
    "admin.goods.import.success": "✅ 导入完成：读取 {total} 条，新增 {added} 条，重复 {duplicate} 条。",

    "btn.pay.easypay": "💳 易支付",

    "payments.easypay.qr_caption": "💳 易支付充值：{amount} {currency}\n请扫描下方二维码完成付款。支付完成后余额会自动到账；如未到账，请点击“检查支付”。",

    "payments.crypto.qr_caption": "🪙 虚拟币充值：{amount} {currency}\n网络：{network}\n仅接受 USDT。请扫描二维码完成付款，支付成功后系统会自动回调并增加余额。\n如未到账，请稍后点击“检查支付”。",

    "history.payment": "? USDT ?????{amount} {currency}??{status}",
    "history.payment.pending": "????",
    "history.payment.succeeded": "??",
    "history.payment.failed": "ʧ??",

    "payments.cancelled": "支付已取消，你可以重新发起充值。",
    "btn.cancel_payment": "✖ 取消支付",

    "payments.gomod.qr_caption": "BSC / BEP20 USDT 充值\n请手动输入付款金额：<b>{amount} USDT</b>\n必须按此精确金额付款，不能按整数充值金额转账。\n收款地址：<code>{address}</code>\n链上达到 {confirmations} 次确认后自动到账。",

}

def localize(key: str, /, **kwargs: Any) -> str:
    """
    Get translation by key.
    Fallback: current locale -> DEFAULT_LOCALE -> the key itself.
    """
    loc = get_locale()

    if loc == "zh" and key in ZH_OVERRIDES:
        text = ZH_OVERRIDES[key]
    else:
        text = TRANSLATIONS.get(loc, {}).get(key)
    if text is None:
        text = TRANSLATIONS.get(DEFAULT_LOCALE, {}).get(key)
    if text is None:
        text = key

    if kwargs:
        try:
            text = text.format(**kwargs)
        except (KeyError, ValueError, TypeError) as e:
            logger.error(f"Failed to format translation key '{key}' with kwargs {kwargs}: {e}")

    return str(text)

"""
بوت الزبائن - متجر الفضائل
Customer Bot for Sewing Shop
"""

import html
import logging
import os
import re

from dotenv import load_dotenv
from telegram import (
    InlineKeyboardButton as Btn,
    InlineKeyboardMarkup as Markup,
    InputMediaPhoto,
    Update,
)
from telegram.error import BadRequest
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler, ContextTypes,
    ConversationHandler, MessageHandler, TypeHandler, filters,
)
from telegram.request import HTTPXRequest

from database import (
    clear_cart, get_cart, get_order_by_code, get_order_summary,
    get_product_by_id, load_products, run_db, save_cart,
    save_order, save_order_with_items,
)

load_dotenv()
logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logger = logging.getLogger("customer_bot")

# ═══ الحالات ═══
ASK_NAME, ASK_PHONE, ASK_ADDRESS, CONFIRM, ASK_DYNAMIC_ATTR, ASK_TRACK_CODE, ASK_NOTE = range(7)

# ═══ الثوابت ═══
CHANNEL_URL = os.getenv("CHANNEL_URL", "https://t.me/+Oxpv5bHOJFBlZmE0")
CONTACT_BOT_URL = os.getenv("CONTACT_BOT_URL", "https://t.me/alfadail_support_bot")

MAX_QTY = 10          # أقصى كمية للمنتج الواحد في السلة
MAX_CART_ITEMS = 20   # أقصى عدد منتجات مختلفة في السلة
MAX_NOTE_LEN = 500    # أقصى طول لملاحظات الزبونة على الطلب

CATEGORIES = {
    "jalabib": "👗 جلابيب", "accessories": "💍 أكسسوارات",
    "perfumes": "🧴 عطور", "oils": "🌿 زيوت",
    "home": "🏠 مستلزمات منزلية", "other": "🛍️ آخر",
}
PRODUCT_ATTR_LABELS = {
    "colors": "🎨 الألوان", "sizes": "📏 المقاسات", "volume": "🧴 السعة",
    "weight": "⚖️ الوزن", "details": "📝 التفاصيل",
}
CHOICE_LABELS = {"colors": "🎨 اللون", "sizes": "📏 المقاس", "volume": "🧴 السعة"}
STATUS_EMOJI = {"قيد المراجعة": "🕒", "تم الشحن": "🚚", "مكتمل": "✅", "مدفوع": "💰", "ملغي": "❌"}

ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
SESSION_KEYS = ("order", "remaining_attrs", "current_attr")


# ═══════════════════════════════════════════
# أدوات مساعدة
# ═══════════════════════════════════════════
def esc(value) -> str:
    """تهريب النص قبل وضعه في رسائل HTML (يمنع كسر الرسالة من نص الزبونة)"""
    return html.escape(str(value)) if value is not None else ""


def normalize_phone(text: str):
    """يرجع الرقم منظفاً أو None إن كان غير صالح (يقبل الأرقام العربية)"""
    t = re.sub(r"[\s\-().]", "", text.translate(ARABIC_DIGITS))
    return t if re.fullmatch(r"(\+213|00213|213|0)[1-9]\d{7,8}", t) else None


def clear_session(context: ContextTypes.DEFAULT_TYPE):
    for key in SESSION_KEYS:
        context.user_data.pop(key, None)


def cart_total(cart) -> int:
    return sum(i["price"] * i["quantity"] for i in cart)


def home_markup():
    return Markup([[Btn("🏠 العودة للرئيسية", callback_data="back_home")]])


async def show_text(query, text, markup=None):
    """يعرض نصاً مكان الرسالة الحالية (إن كانت صورة تُحذف ويُرسل نص جديد)"""
    msg = query.message
    if msg.photo:
        try:
            await msg.delete()
        except Exception:
            pass
        await msg.chat.send_message(text, parse_mode="HTML", reply_markup=markup)
        return
    try:
        await query.edit_message_text(text, parse_mode="HTML", reply_markup=markup)
    except BadRequest as e:
        if "not modified" not in str(e).lower():
            raise


async def safe_edit(query, text, markup=None):
    """يعدّل نص الرسالة أو تعليق الصورة حسب نوعها (دون حذفها)"""
    try:
        if query.message.photo:
            await query.edit_message_caption(caption=text, parse_mode="HTML", reply_markup=markup)
        else:
            await query.edit_message_text(text, parse_mode="HTML", reply_markup=markup)
    except BadRequest as e:
        if "not modified" not in str(e).lower():
            raise


async def notify_admins(context: ContextTypes.DEFAULT_TYPE, text: str):
    """إشعار الإدارة (ADMIN_CHAT_ID يقبل عدة معرّفات مفصولة بفاصلة)"""
    ids = [x.strip() for x in os.getenv("ADMIN_CHAT_ID", "").split(",") if x.strip()]
    for chat_id in ids:
        try:
            await context.bot.send_message(chat_id=int(chat_id), text=text, parse_mode="HTML")
        except Exception as e:
            logger.warning("فشل إرسال الإشعار إلى %s: %s", chat_id, e)


# ═══════════════════════════════════════════
# القائمة الرئيسية والترحيب
# ═══════════════════════════════════════════
def get_main_keyboard():
    rows, row = [], []
    for cat_id, name in CATEGORIES.items():
        row.append(Btn(name, callback_data=f"cat_{cat_id}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows += [
        [Btn("✨ عرض كل المنتجات", callback_data="all_products_0")],
        [Btn("🛒 سلة المشتريات", callback_data="view_cart")],
        [Btn("📦 تتبع طلبي", callback_data="track_order")],
        [Btn("🛍️ زيارة القناة", url=CHANNEL_URL), Btn("📞 تواصل معنا", url=CONTACT_BOT_URL)],
    ]
    return Markup(rows)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_name = esc(update.effective_user.first_name or "عزيزتي")

    # رابط ذكي قادم من القناة: ?start=product_<id>
    args = context.args
    if args and args[0].startswith("product_"):
        try:
            product_id = int(args[0].split("_", 1)[1])
        except ValueError:
            product_id = None
        product = await run_db(get_product_by_id, product_id) if product_id else None
        if product:
            kb = Markup([
                [Btn("🛒 اطلبيه الآن", callback_data=f"order_dyn_{product['id']}")],
                [Btn("➕ أضيفي للسلة", callback_data=f"add_to_cart_{product['id']}")],
                [Btn("👗 تصفح كل المنتجات", callback_data="back_home")],
            ])
            text = f"أهلاً بكِ {user_name} 🌸\nلاحظتُ إعجابكِ بهذا المنتج:\n\n{product_caption(product)}"
            if product.get("photo"):
                try:
                    await update.message.reply_photo(product["photo"], caption=text, parse_mode="HTML", reply_markup=kb)
                    return
                except BadRequest as e:
                    logger.warning("فشل إرسال صورة المنتج: %s", e)
            await update.message.reply_text(text, parse_mode="HTML", reply_markup=kb)
            return

    await update.message.reply_text(
        f"أهلاً بكِ {user_name} في متجر الخياطة اليدوية 🌸\n\n"
        "نحن نقدم لكِ أفضل المنتجات.\nاختاري ما يهمكِ:",
        parse_mode="HTML",
        reply_markup=get_main_keyboard(),
    )


async def start_and_leave(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/start أثناء الطلب: يُنهي المحادثة ثم يعرض الترحيب"""
    clear_session(context)
    await start(update, context)
    return ConversationHandler.END


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    clear_session(context)
    await update.message.reply_text("❌ تم الإلغاء.", reply_markup=get_main_keyboard())
    return ConversationHandler.END


# ═══════════════════════════════════════════
# تصفح المنتجات
# ═══════════════════════════════════════════
def product_caption(p) -> str:
    lines = [f"<b>{esc(p['name'])}</b>", "", f"💰 السعر: {p['price']} دج"]
    for key, value in (p.get("attributes") or {}).items():
        if isinstance(value, list):
            value = "، ".join(str(i).strip() for i in value)
        lines.append(f"{PRODUCT_ATTR_LABELS.get(key, key)}: {esc(value)}")
    desc = (p.get("description") or "").strip()
    if desc:
        lines += ["", f"<i>{esc(desc[:500])}</i>"]
    return "\n".join(lines)


def product_keyboard(p, nav_prefix, page, total):
    kb = [
        [Btn("🛒 اطلب الآن", callback_data=f"order_dyn_{p['id']}")],
        [Btn("➕ أضيفي للسلة", callback_data=f"add_to_cart_{p['id']}")],
    ]
    nav = []
    if page > 0:
        nav.append(Btn("⬅️ السابق", callback_data=f"{nav_prefix}_{page - 1}"))
    nav.append(Btn(f"{page + 1}/{total}", callback_data="ignore"))
    if page < total - 1:
        nav.append(Btn("التالي ➡️", callback_data=f"{nav_prefix}_{page + 1}"))
    kb.append(nav)
    kb.append([Btn("🛒 السلة", callback_data="view_cart"), Btn("⬅️ رجوع للأقسام", callback_data="back_home")])
    return kb


async def render_product(query, p, keyboard):
    caption, photo, markup, msg = product_caption(p), p.get("photo"), Markup(keyboard), query.message
    try:
        if photo and msg.photo:
            await query.edit_message_media(
                InputMediaPhoto(media=photo, caption=caption, parse_mode="HTML"), reply_markup=markup)
            return
        if not photo and not msg.photo:
            await query.edit_message_text(caption, parse_mode="HTML", reply_markup=markup)
            return
    except BadRequest as e:
        if "not modified" in str(e).lower():
            return
        logger.warning("فشل تعديل المنتج، سيُرسل بشكل جديد: %s", e)

    # نوع الرسالة تغيّر (صورة <-> نص) أو فشل التعديل
    try:
        await msg.delete()
    except Exception:
        pass
    if photo:
        try:
            await msg.chat.send_photo(photo=photo, caption=caption, parse_mode="HTML", reply_markup=markup)
            return
        except BadRequest as e:
            logger.warning("فشل إرسال الصورة: %s", e)
    await msg.chat.send_message(caption, parse_mode="HTML", reply_markup=markup)


async def show_page(query, products, page, nav_prefix):
    page = max(0, min(page, len(products) - 1))
    p = products[page]
    await render_product(query, p, product_keyboard(p, nav_prefix, page, len(products)))


async def show_home(query):
    """رسالة جديدة بالقائمة الرئيسية مع إزالة أزرار القديمة (تبقى الفاتورة ظاهرة)"""
    try:
        await query.message.chat.send_message(
            "أهلاً بكِ في متجر الخياطة العصرية 🌸\n\nاختاري ما يهمكِ:", reply_markup=get_main_keyboard())
        await query.edit_message_reply_markup(reply_markup=None)
    except BadRequest as e:
        logger.warning("show_home: %s", e)


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data

    if data == "ignore":
        return
    if data == "back_home":
        await show_home(query)
        return

    try:
        if data.startswith("cat_"):
            cat_id, page = data[4:], 0
        elif data.startswith("page_"):
            cat_id, page_str = data[5:].rsplit("_", 1)
            page = int(page_str)
        elif data.startswith("all_products_"):
            products = await run_db(load_products)
            if not products:
                await show_text(query, "📭 لا توجد منتجات حالياً في المتجر.", home_markup())
                return
            await show_page(query, products, int(data.rsplit("_", 1)[1]), "all_products")
            return
        else:
            return
    except ValueError:
        return

    products = [p for p in await run_db(load_products) if p.get("category") == cat_id]
    if not products:
        await show_text(query, f"لا توجد منتجات حالياً في قسم {CATEGORIES.get(cat_id, cat_id)}.", home_markup())
        return
    await show_page(query, products, page, f"page_{cat_id}")


# ═══════════════════════════════════════════
# السلة (محفوظة في قاعدة البيانات)
# ═══════════════════════════════════════════
async def add_to_cart(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    product_id = int(query.data.replace("add_to_cart_", ""))
    product = await run_db(get_product_by_id, product_id)
    if not product:
        await query.answer("⚠️ هذا المنتج لم يعد متوفراً.", show_alert=True)
        return

    uid = query.from_user.id
    cart = await run_db(get_cart, uid)
    item = next((i for i in cart if i["id"] == product_id), None)
    if item:
        if item["quantity"] >= MAX_QTY:
            await query.answer(f"⚠️ الحد الأقصى {MAX_QTY} قطع لكل منتج.", show_alert=True)
            return
        item["quantity"] += 1
    else:
        if len(cart) >= MAX_CART_ITEMS:
            await query.answer("⚠️ السلة ممتلئة.", show_alert=True)
            return
        cart.append({"id": product["id"], "name": product["name"], "price": product["price"], "quantity": 1})

    if await run_db(save_cart, uid, cart):
        await query.answer(f"✅ أُضيف إلى السلة ({sum(i['quantity'] for i in cart)} قطعة)")
    else:
        await query.answer("⚠️ تعذّر حفظ السلة، حاولي مجدداً.", show_alert=True)


async def render_cart(query, uid):
    cart = await run_db(get_cart, uid)
    if not cart:
        await show_text(query, "🛒 سلتكِ فارغة حالياً.\nتصفّحي المنتجات وأضيفي ما يعجبكِ!",
                        Markup([[Btn("🛍️ تصفح المنتجات", callback_data="back_home")]]))
        return

    lines, kb = ["🛒 <b>سلة مشترياتكِ:</b>\n"], []
    for i in cart:
        lines.append(f"▪️ {esc(i['name'])} ×{i['quantity']} — {i['price'] * i['quantity']} دج")
        kb.append([
            Btn("➖", callback_data=f"cart_dec_{i['id']}"),
            Btn(f"{i['name'][:14]} ×{i['quantity']}", callback_data="ignore"),
            Btn("➕", callback_data=f"cart_inc_{i['id']}"),
            Btn("🗑️", callback_data=f"remove_from_cart_{i['id']}"),
        ])
    lines.append(f"\n💰 <b>الإجمالي: {cart_total(cart)} دج</b>")
    kb.append([Btn("✅ إتمام الطلب", callback_data="checkout_cart")])
    kb.append([Btn("⬅️ رجوع للأقسام", callback_data="back_home")])
    await show_text(query, "\n".join(lines), Markup(kb))


async def view_cart(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await render_cart(query, query.from_user.id)


async def change_quantity(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    _, action, pid = query.data.split("_")
    uid, pid = query.from_user.id, int(pid)

    cart = await run_db(get_cart, uid)
    for item in cart:
        if item["id"] == pid:
            item["quantity"] += 1 if action == "inc" else -1
            item["quantity"] = min(item["quantity"], MAX_QTY)
            break
    cart = [i for i in cart if i["quantity"] > 0]
    await run_db(save_cart, uid, cart)
    await render_cart(query, uid)


async def remove_from_cart(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer("🗑️ تم الحذف")
    pid, uid = int(query.data.replace("remove_from_cart_", "")), query.from_user.id
    cart = [i for i in await run_db(get_cart, uid) if i["id"] != pid]
    await run_db(save_cart, uid, cart)
    await render_cart(query, uid)


async def refresh_cart(cart):
    """يطابق السلة مع المنتجات الحالية: يحذف غير المتوفر ويحدّث الأسعار"""
    current = {p["id"]: p for p in await run_db(load_products)}
    fresh, changed = [], False
    for item in cart:
        p = current.get(item["id"])
        if not p:
            changed = True
            continue
        if p["price"] != item["price"] or p["name"] != item["name"]:
            changed = True
        fresh.append({"id": p["id"], "name": p["name"], "price": p["price"], "quantity": item["quantity"]})
    return fresh, changed


# ═══════════════════════════════════════════
# استمارة الطلب
# ═══════════════════════════════════════════
async def order_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    clear_session(context)

    # ── طلب السلة ──
    if query.data == "checkout_cart":
        uid = query.from_user.id
        cart = await run_db(get_cart, uid)
        cart, changed = await refresh_cart(cart)
        if not cart:
            await run_db(save_cart, uid, [])
            await query.answer("سلتكِ فارغة!", show_alert=True)
            return ConversationHandler.END
        if changed:
            await run_db(save_cart, uid, cart)
        await query.answer()

        total = cart_total(cart)
        context.user_data["order"] = {"mode": "cart", "cart": cart, "total": total}
        note = "⚠️ <i>تم تحديث السلة حسب الأسعار والتوفر الحالي.</i>\n\n" if changed else ""
        await show_text(query, f"📝 ممتاز! لنبدأ طلبكِ.\n\n{note}💰 <b>الإجمالي: {total} دج</b>\n\nما هو <b>اسمكِ الكامل</b>؟")
        return ASK_NAME

    # ── طلب مباشر لمنتج واحد ──
    product_id = int(query.data.replace("order_dyn_", ""))
    product = await run_db(get_product_by_id, product_id)
    if not product:
        await query.answer("⚠️ هذا المنتج لم يعد متوفراً.", show_alert=True)
        return ConversationHandler.END
    await query.answer()

    context.user_data["order"] = {
        "mode": "single", "product_id": product["id"], "product": product["name"],
        "price": product["price"], "options": {},
    }
    context.user_data["remaining_attrs"] = [
        {"key": k, "options": v}
        for k, v in (product.get("attributes") or {}).items()
        if isinstance(v, list) and v
    ]
    return await ask_next_attr(query, context)


async def ask_next_attr(query, context):
    order = context.user_data["order"]
    remaining = context.user_data.get("remaining_attrs", [])

    if not remaining:
        await safe_edit(query, f"📝 ممتاز! لنبدأ طلبكِ لـ <b>{esc(order['product'])}</b>.\n\nما هو <b>اسمكِ الكامل</b>؟")
        return ASK_NAME

    attr = remaining.pop(0)
    context.user_data["current_attr"] = attr
    kb = [[Btn(str(opt), callback_data=f"attr_{i}")] for i, opt in enumerate(attr["options"])]
    kb.append([Btn("❌ إلغاء", callback_data="back_home")])
    label = CHOICE_LABELS.get(attr["key"], attr["key"])
    await safe_edit(query, f"📝 لنبدأ طلبكِ لـ <b>{esc(order['product'])}</b>.\n\nاختاري <b>{label}</b>:", Markup(kb))
    return ASK_DYNAMIC_ATTR


async def get_dynamic_attr(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    order, attr = context.user_data.get("order"), context.user_data.get("current_attr")
    if not order or not attr:
        await show_text(query, "⌛ انتهت جلسة الطلب. ابدئي من جديد.", home_markup())
        return ConversationHandler.END

    try:
        value = attr["options"][int(query.data.replace("attr_", ""))]
    except (ValueError, IndexError):
        return ASK_DYNAMIC_ATTR
    order["options"][attr["key"]] = str(value)
    return await ask_next_attr(query, context)


async def session_expired(update: Update):
    await update.message.reply_text("⌛ انتهت جلسة الطلب. ابدئي من جديد بـ /start")
    return ConversationHandler.END


async def get_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    order = context.user_data.get("order")
    if not order:
        return await session_expired(update)
    name = update.message.text.strip()
    if not 3 <= len(name) <= 60:
        await update.message.reply_text("⚠️ أدخلي اسمكِ الكامل (3 إلى 60 حرفاً).")
        return ASK_NAME
    order["name"] = name
    await update.message.reply_text("📞 جيد! الآن، ما هو <b>رقم هاتفكِ</b>؟", parse_mode="HTML")
    return ASK_PHONE


async def get_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    order = context.user_data.get("order")
    if not order:
        return await session_expired(update)
    phone = normalize_phone(update.message.text)
    if not phone:
        await update.message.reply_text("⚠️ رقم غير صالح. مثال: 0550123456")
        return ASK_PHONE
    order["phone"] = phone
    await update.message.reply_text(
        "📍 رائع! الآن، ما هو <b>عنوانكِ بالتفصيل</b> (الولاية، البلدية، الشارع)؟", parse_mode="HTML")
    return ASK_ADDRESS


def build_summary(order) -> str:
    lines = ["<b>ملخص طلبكِ:</b>\n"]
    if order["mode"] == "cart":
        lines += [f"▪️ {esc(i['name'])} ×{i['quantity']} — {i['price'] * i['quantity']} دج" for i in order["cart"]]
        lines.append(f"\n💰 <b>الإجمالي: {order['total']} دج</b>\n")
    else:
        lines.append(f"📦 المنتج: {esc(order['product'])}")
        for key, value in order["options"].items():
            lines.append(f"{CHOICE_LABELS.get(key, key)}: {esc(value)}")
        lines.append(f"💰 السعر: {order['price']} دج\n")
    lines += [
        f"👤 الاسم: {esc(order['name'])}",
        f"📞 الهاتف: {esc(order['phone'])}",
        f"📍 العنوان: {esc(order['address'])}",
    ]
    if order.get("note"):
        lines.append(f"📝 ملاحظاتكِ: {esc(order['note'])}")
    lines.append("\nهل تؤكدين الطلب؟")
    return "\n".join(lines)


async def get_address(update: Update, context: ContextTypes.DEFAULT_TYPE):
    order = context.user_data.get("order")
    if not order:
        return await session_expired(update)
    address = update.message.text.strip()
    if len(address) < 10:
        await update.message.reply_text("⚠️ العنوان قصير. اكتبي الولاية والبلدية والشارع.")
        return ASK_ADDRESS
    order["address"] = address

    sent = await update.message.reply_text(
        "📝 هل لديكِ <b>تفاصيل أو ملاحظات</b> على طلبكِ؟\n"
        "(مثال: لون مختلف، تعديل في القياس، وقت مناسب للتوصيل)\n\n"
        "اكتبيها الآن، أو اضغطي «تخطي».",
        parse_mode="HTML",
        reply_markup=Markup([[Btn("⏭️ تخطي", callback_data="note_skip")]]),
    )
    order["note_prompt_id"] = sent.message_id
    return ASK_NOTE


def confirm_keyboard():
    return Markup([
        [Btn("✅ نعم، تأكيد", callback_data="confirm_yes")],
        [Btn("❌ إلغاء", callback_data="confirm_no")],
    ])


async def get_note(update: Update, context: ContextTypes.DEFAULT_TYPE):
    order = context.user_data.get("order")
    if not order:
        return await session_expired(update)
    note = update.message.text.strip()
    if len(note) > MAX_NOTE_LEN:
        await update.message.reply_text(f"⚠️ الملاحظات طويلة. اختصريها في حدود {MAX_NOTE_LEN} حرف.")
        return ASK_NOTE
    order["note"] = note

    prompt_id = order.pop("note_prompt_id", None)
    if prompt_id:  # نزيل زر «تخطي» من رسالة السؤال
        try:
            await context.bot.edit_message_reply_markup(
                chat_id=update.effective_chat.id, message_id=prompt_id, reply_markup=None)
        except BadRequest:
            pass
    await update.message.reply_text(build_summary(order), parse_mode="HTML", reply_markup=confirm_keyboard())
    return CONFIRM


async def skip_note(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    order = context.user_data.get("order")
    if not order:
        await show_text(query, "⌛ انتهت جلسة الطلب. ابدئي من جديد.", home_markup())
        return ConversationHandler.END
    order["note"] = ""
    order.pop("note_prompt_id", None)
    await show_text(query, build_summary(order), confirm_keyboard())
    return CONFIRM


async def confirm_order(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query

    if query.data != "confirm_yes":
        await query.answer()
        clear_session(context)
        await show_text(query, "❌ تم إلغاء الطلب. يمكنكِ التجول في المتجر.", home_markup())
        return ConversationHandler.END

    order = context.user_data.pop("order", None)  # pop يمنع تكرار الطلب عند الضغط مرتين
    if not order:
        await query.answer("تمت معالجة هذا الطلب سابقاً.", show_alert=True)
        return ConversationHandler.END
    await query.answer("⏳ جاري تسجيل طلبكِ...")

    user = query.from_user
    username = user.username or "لا يوجد"

    if order["mode"] == "cart":
        info = {"id": user.id, "name": order["name"], "phone": order["phone"],
                "address": order["address"], "username": username, "note": order.get("note", "")}
        saved = await run_db(save_order_with_items, info, order["cart"], order["total"])
    else:
        opts = order["options"]
        data = {
            "product": order["product"], "product_id": order["product_id"],
            "color": opts.get("colors", ""), "size": opts.get("sizes", ""), "volume": opts.get("volume", ""),
            "customer_name": order["name"], "customer_phone": order["phone"],
            "customer_address": order["address"], "customer_username": username,
            "customer_id": user.id, "total_price": order["price"],
        }
        if order.get("note"):
            data["customer_note"] = order["note"]
        saved = await run_db(save_order, data)

    if not saved:
        context.user_data["order"] = order  # نسمح بإعادة المحاولة
        await query.message.chat.send_message("⚠️ حدث خطأ أثناء تسجيل طلبكِ. اضغطي «تأكيد» مرة أخرى بعد قليل.")
        return CONFIRM

    order_code = saved[0].get("order_code", "غير متوفر")
    if order["mode"] == "cart":
        await run_db(clear_cart, user.id)

    # ── فاتورة الزبونة ──
    receipt = build_summary(order).replace("<b>ملخص طلبكِ:</b>", "✅ <b>تم استلام طلبكِ بنجاح!</b>") \
                                  .replace("\nهل تؤكدين الطلب؟", "")
    receipt += f"\n🆔 <b>رقم طلبكِ:</b> <code>{order_code}</code>\n<i>(احتفظي بهذا الرقم لتتبع طلبكِ)</i>"
    kb = Markup([
        [Btn("📦 تتبع طلبي الآن", callback_data=f"track_order_{order_code}")],
        [Btn("🏠 العودة للرئيسية", callback_data="back_home")],
    ])
    await show_text(query, receipt, kb)

    # ── إشعار الإدارة ──
    if order["mode"] == "cart":
        products_text = "\n".join(f"  - {esc(i['name'])} ×{i['quantity']}" for i in order["cart"])
        admin_text = f"🔔 <b>طلب جديد (سلة)</b>\n\n📦 <b>المنتجات:</b>\n{products_text}\n💰 <b>الإجمالي:</b> {order['total']} دج\n"
    else:
        opts_text = "".join(f"{CHOICE_LABELS.get(k, k)}: {esc(v)}\n" for k, v in order["options"].items())
        admin_text = f"🔔 <b>طلب جديد (مباشر)</b>\n\n📦 <b>المنتج:</b> {esc(order['product'])}\n{opts_text}💰 <b>السعر:</b> {order['price']} دج\n"
    admin_text += (
        f"🆔 <b>رقم الطلب:</b> <code>{order_code}</code>\n"
        f"👤 الاسم: {esc(order['name'])}\n📞 الهاتف: {esc(order['phone'])}\n"
        f"📍 العنوان: {esc(order['address'])}\n🆔 حساب الزبونة: @{esc(username)}"
    )
    if order.get("note"):
        admin_text += f"\n\n📝 <b>ملاحظات الزبونة:</b>\n{esc(order['note'])}"
    await notify_admins(context, admin_text)
    return ConversationHandler.END


# ═══════════════════════════════════════════
# تتبع الطلب
# ═══════════════════════════════════════════
async def build_tracking_text(order) -> str:
    line, total = await run_db(get_order_summary, order)
    status = order.get("status", "قيد المراجعة")
    return (
        f"📦 <b>تفاصيل طلبكِ:</b>\n\n"
        f"🆔 رقم الطلب: <code>{esc(order.get('order_code'))}</code>\n"
        f"🛍️ المنتجات: {esc(line)}\n"
        f"💰 الإجمالي: {esc(total)} دج\n"
        f"📊 الحالة: {STATUS_EMOJI.get(status, '🕒')} <b>{esc(status)}</b>"
    )


async def ask_for_track_code(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await show_text(
        query,
        "📦 أرسلي <b>رقم الطلب</b> الخاص بكِ (مثال: ORD-1A2B3C4D):\n(أو أرسلي /start للإلغاء)",
        Markup([[Btn("⬅️ رجوع للرئيسية", callback_data="back_home")]]),
    )
    return ASK_TRACK_CODE


async def get_track_code(update: Update, context: ContextTypes.DEFAULT_TYPE):
    code = update.message.text.strip().upper()
    order = await run_db(get_order_by_code, code)
    # الطلب يُعرض لصاحبته فقط
    if not order or order.get("customer_id") != update.effective_user.id:
        await update.message.reply_text("❌ لم أجد طلباً بهذا الرقم على حسابكِ. تأكدي منه وأعيدي الإرسال:")
        return ASK_TRACK_CODE

    await update.message.reply_text(await build_tracking_text(order), parse_mode="HTML", reply_markup=home_markup())
    return ConversationHandler.END


async def track_order_direct(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    code = query.data.replace("track_order_", "").strip().upper()
    order = await run_db(get_order_by_code, code)

    if not order or order.get("customer_id") != query.from_user.id:
        await show_text(query, f"❌ لم يتم العثور على طلب برقم: <code>{esc(code)}</code>", home_markup())
        return
    await show_text(query, await build_tracking_text(order), home_markup())


# ═══════════════════════════════════════════
# الخروج من المحادثة والأخطاء
# ═══════════════════════════════════════════
async def leave_order(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """ضغط زر تصفح أثناء الطلب: ننهي الطلب وننفذ الزر"""
    clear_session(context)
    if update.callback_query.data == "view_cart":
        await view_cart(update, context)
    else:
        await button_handler(update, context)
    return ConversationHandler.END


async def order_timeout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    clear_session(context)
    if update.effective_chat:
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text="⌛ انتهت مهلة الطلب. يمكنكِ البدء من جديد بـ /start",
        )
    return ConversationHandler.END


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("خطأ غير معالج", exc_info=context.error)
    if isinstance(update, Update) and update.effective_chat:
        try:
            await context.bot.send_message(
                chat_id=update.effective_chat.id,
                text="⚠️ حدث خطأ غير متوقع. حاولي مجدداً أو أرسلي /start",
            )
        except Exception:
            pass


# ═══════════════════════════════════════════
# التشغيل
# ═══════════════════════════════════════════
def build_app(webhook_mode: bool = False) -> Application:
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise ValueError("⚠️ BOT_TOKEN غير موجود في متغيرات البيئة")
    if not os.getenv("ADMIN_CHAT_ID"):
        logger.warning("ADMIN_CHAT_ID غير معيّن، لن تصل إشعارات الطلبات!")

    request = HTTPXRequest(connect_timeout=30.0, read_timeout=30.0, write_timeout=30.0, pool_timeout=30.0)
    builder = Application.builder().token(token).request(request)
    # في main_all (webhook_mode=True) يسلّم الخادم الخارجي التحديثات، فلا حاجة لـ Updater
    builder = builder.updater(None) if webhook_mode else builder.get_updates_request(request)
    app = builder.build()
    app.add_error_handler(error_handler)

    order_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(order_start, pattern=r"^order_dyn_\d+$"),
            CallbackQueryHandler(order_start, pattern=r"^checkout_cart$"),
            CallbackQueryHandler(ask_for_track_code, pattern=r"^track_order$"),
        ],
        states={
            ASK_DYNAMIC_ATTR: [CallbackQueryHandler(get_dynamic_attr, pattern=r"^attr_\d+$")],
            ASK_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_name)],
            ASK_PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_phone)],
            ASK_ADDRESS: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_address)],
            ASK_NOTE: [
                CallbackQueryHandler(skip_note, pattern=r"^note_skip$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, get_note),
            ],
            CONFIRM: [CallbackQueryHandler(confirm_order, pattern=r"^confirm_(yes|no)$")],
            ASK_TRACK_CODE: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_track_code)],
            ConversationHandler.TIMEOUT: [TypeHandler(Update, order_timeout)],
        },
        fallbacks=[
            CommandHandler("start", start_and_leave),
            CommandHandler("cancel", cancel),
            CallbackQueryHandler(leave_order, pattern=r"^(back_home|cat_.*|page_.*|all_products_.*|view_cart)$"),
        ],
        allow_reentry=True,
        conversation_timeout=600,
    )
    app.add_handler(order_conv)  # قبل المعالجات العامة

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(CallbackQueryHandler(add_to_cart, pattern=r"^add_to_cart_\d+$"))
    app.add_handler(CallbackQueryHandler(view_cart, pattern=r"^view_cart$"))
    app.add_handler(CallbackQueryHandler(change_quantity, pattern=r"^cart_(inc|dec)_\d+$"))
    app.add_handler(CallbackQueryHandler(remove_from_cart, pattern=r"^remove_from_cart_\d+$"))
    app.add_handler(CallbackQueryHandler(track_order_direct, pattern=r"^track_order_.+$"))
    app.add_handler(CallbackQueryHandler(button_handler))  # آخر معالج

    return app


def main():
    app = build_app()

    if os.environ.get("RENDER") and os.environ.get("WEBHOOK_URL"):
        port = int(os.environ.get("PORT", 8080))
        logger.info("تشغيل البوت في وضع Webhook على المنفذ %s", port)
        app.run_webhook(
            listen="0.0.0.0", port=port, url_path="webhook",
            webhook_url=f"{os.environ['WEBHOOK_URL']}/webhook",
            secret_token=os.getenv("WEBHOOK_SECRET") or None,
            drop_pending_updates=False,
        )
    else:
        logger.info("تشغيل البوت في وضع Polling (محلي)")
        app.run_polling()


if __name__ == "__main__":
    main()
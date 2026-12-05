"""
بوت الإدارة - متجر الفضائل
Admin Bot for Sewing Shop
"""

import asyncio
import html
import json
import logging
import os
import re
import uuid
from functools import lru_cache, wraps

from dotenv import load_dotenv
from telegram import (
    Bot,
    InlineKeyboardButton as Btn,
    InlineKeyboardMarkup as Markup,
    InputMediaPhoto,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.error import BadRequest, TelegramError
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler, ContextTypes,
    ConversationHandler, MessageHandler, TypeHandler, filters,
)
from telegram.request import HTTPXRequest

load_dotenv()

from database import (  # noqa: E402  (بعد load_dotenv)
    compress_image, delete_images_by_urls, delete_product, get_all_orders,
    get_order_by_id, get_order_summary, get_product_by_id, get_sales_statistics,
    load_products, run_db, save_product, search_products_by_name,
    set_product_active, update_order_status, update_product, upload_image_to_supabase,
)

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logger = logging.getLogger("admin_bot")

# ═══════════════════════════════════════════
# الحالات
# ═══════════════════════════════════════════
(CHOOSE_CATEGORY, ASK_PHOTO, ASK_NAME, ASK_PRICE, ASK_COST_PRICE,
 ASK_DYNAMIC_ATTR, ASK_DESC, PREVIEW_PRODUCT) = range(8)
EDIT_ID, EDIT_FIELD, EDIT_VALUE = range(10, 13)
DELETE_ID, DELETE_CONFIRM = range(13, 15)
ASK_PHOTOS_ID, ASK_MORE_PHOTOS = range(20, 22)
ASK_SEARCH_QUERY = 30

# ═══════════════════════════════════════════
# الثوابت
# ═══════════════════════════════════════════
MAX_PHOTOS = 10
MAX_DESC_LEN = 500
BOT_USERNAME = os.getenv("CUSTOMER_BOT_USERNAME", "sewingFadha_il_bot")
ADMIN_IDS = {x.strip() for x in os.getenv("ADMIN_ID", "").split(",") if x.strip()}

ATTR_QUESTIONS = {
    "colors": "🎨 ما الألوان المتاحة؟ (افصلي بينها بفاصلة)",
    "sizes": "📏 ما المقاسات المتاحة؟ (افصلي بينها بفاصلة)",
    "volume": "🧴 ما هو حجم/سعة المنتج؟ (مثال: 50ml)",
    "weight": "⚖️ ما هو وزن المنتج؟ (مثال: 1kg)",
    "details": "📝 أضيفي تفاصيل إضافية (مثال: قطن، مصنوع يدوياً)",
}
ATTR_LABELS = {
    "colors": "🎨 الألوان", "sizes": "📏 المقاسات", "volume": "🧴 السعة",
    "weight": "⚖️ الوزن", "details": "📝 التفاصيل",
}
LIST_ATTRS = ("colors", "sizes")

# تُستخدم فقط إن لم يوجد products.json
DEFAULT_CATEGORIES = {
    "jalabib": {"name": "👗 جلابيب", "attributes": ["colors", "sizes", "details"]},
    "accessories": {"name": "💍 أكسسوارات", "attributes": ["colors", "details"]},
    "perfumes": {"name": "🧴 عطور", "attributes": ["volume", "details"]},
    "oils": {"name": "🌿 زيوت", "attributes": ["volume", "details"]},
    "home": {"name": "🏠 مستلزمات منزلية", "attributes": ["colors", "details"]},
    "other": {"name": "🛍️ آخر", "attributes": ["details"]},
}

# ═══ الأزرار الثابتة ═══
BTN_ADD, BTN_LIST, BTN_SEARCH = "➕ إضافة منتج", "📦 عرض المنتجات", "🔍 بحث عن منتج"
BTN_STATS, BTN_HIDDEN, BTN_REPORT = "📊 الإحصائيات", "🚫 المنتجات المخفية", "📈 تقارير المبيعات"
BTN_DELETE, BTN_EDIT = "🗑️ حذف منتج", "✏️ تعديل منتج"
BTN_PHOTOS, BTN_ORDERS = "🖼️ إضافة صور", "📦 الطلبات"
ALL_BUTTONS = [BTN_ADD, BTN_LIST, BTN_SEARCH, BTN_STATS, BTN_HIDDEN, BTN_REPORT,
               BTN_DELETE, BTN_EDIT, BTN_PHOTOS, BTN_ORDERS]
MENU_REGEX = "^(" + "|".join(re.escape(b) for b in ALL_BUTTONS) + ")$"
TEXT = filters.TEXT & ~filters.COMMAND & ~filters.Regex(MENU_REGEX)

# ═══ الطلبات ═══
STATUS_CODES = {"ship": "تم الشحن", "done": "مكتمل", "paid": "مدفوع", "cancel": "ملغي", "reopen": "قيد المراجعة"}
NEXT_ACTIONS = {
    "قيد المراجعة": [("🚚 تم الشحن", "ship"), ("❌ ملغي", "cancel")],
    "تم الشحن": [("✅ مكتمل", "done"), ("❌ ملغي", "cancel")],
    "مكتمل": [("💰 مدفوع", "paid")],
    "ملغي": [("🔄 إعادة فتح الطلب", "reopen")],
}
STATUS_EMOJI = {"قيد المراجعة": "🕒", "تم الشحن": "🚚", "مكتمل": "✅", "مدفوع": "💰", "ملغي": "❌"}

# حقول التعديل: callback -> (عمود القاعدة، النوع، الحد الأدنى)
EDIT_FIELDS = {
    "edit_price": ("price", "int", 1),
    "edit_cost": ("cost_price", "int", 0),
    "edit_name": ("name", "text", None),
    "edit_desc": ("description", "text", None),
}
ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


# ═══════════════════════════════════════════
# أدوات مساعدة
# ═══════════════════════════════════════════
def esc(value) -> str:
    return html.escape(str(value)) if value is not None else ""


def parse_int(text: str, minimum=0):
    """رقم صحيح من نص (يقبل الأرقام العربية والفواصل) أو None"""
    try:
        value = int(re.sub(r"[\s,،]", "", text.translate(ARABIC_DIGITS)))
    except ValueError:
        return None
    return value if value >= minimum else None


def fmt_money(value) -> str:
    return f"{float(value):,.0f}"


@lru_cache(maxsize=1)
def load_categories():
    try:
        with open("products.json", "r", encoding="utf-8") as f:
            cats = json.load(f).get("categories")
        if cats:
            return cats
    except (OSError, ValueError) as e:
        logger.warning("تعذّرت قراءة products.json، سيتم استخدام الأقسام الافتراضية: %s", e)
    return DEFAULT_CATEGORIES


def category_name(cat_id) -> str:
    cats = load_categories()
    return (cats.get(cat_id) or DEFAULT_CATEGORIES.get(cat_id) or {}).get("name", cat_id)


def is_admin(user_id) -> bool:
    return str(user_id) in ADMIN_IDS


async def deny_non_admin(update: Update):
    if update.callback_query:
        await update.callback_query.answer("⛔ ليس لديك صلاحية.", show_alert=True)
    elif update.effective_message:
        await update.effective_message.reply_text("⛔ ليس لديك صلاحية استخدام هذا البوت.")


def admin_only(func):
    """يحمي أي معالج: رسالة أو زر"""
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
        user = update.effective_user
        if not user or not is_admin(user.id):
            await deny_non_admin(update)
            return ConversationHandler.END
        return await func(update, context, *args, **kwargs)
    return wrapper


async def send_long(message, text, **kwargs):
    """تقسيم الرسائل الطويلة (حد تلغرام 4096 حرفاً)"""
    chunk = ""
    for line in text.split("\n"):
        if len(chunk) + len(line) + 1 > 3800:
            await message.reply_text(chunk, **kwargs)
            chunk = ""
        chunk += line + "\n"
    if chunk.strip():
        await message.reply_text(chunk, **kwargs)


async def edit_or_reply(update: Update, text, markup=None):
    """يعدّل رسالة الزر إن وُجدت وإلا يرسل رسالة جديدة"""
    query = update.callback_query
    if query:
        try:
            await query.edit_message_text(text, parse_mode="HTML", reply_markup=markup)
        except BadRequest as e:
            if "not modified" not in str(e).lower():
                raise
    else:
        await update.effective_message.reply_text(text, parse_mode="HTML", reply_markup=markup)


async def session_expired(update: Update):
    await update.effective_message.reply_text("⌛ انتهت الجلسة. ابدئي من جديد.")
    return ConversationHandler.END


def get_channel_id():
    raw = os.getenv("CHANNEL_ID")
    if not raw:
        raise ValueError("CHANNEL_ID غير معيّن")
    try:
        return int(raw)
    except ValueError:
        return raw  # مثال: @my_channel


def build_caption(name, price, attributes, description, product_id, is_preview=False):
    link = f"https://t.me/{BOT_USERNAME}?start=product_{product_id}"
    attrs = ""
    for key, value in (attributes or {}).items():
        if isinstance(value, list):
            value = "، ".join(str(i).strip() for i in value)
        attrs += f"{ATTR_LABELS.get(key, key)}: {esc(value)}\n"
    caption = (
        f"✨ <b>{esc(name)}</b>\n\n"
        f"💰 السعر: {price} دج\n"
        f"{attrs}"
        f"📝 {esc(description)}\n\n"
        f"🛒 <a href='{link}'>اطلبي الآن</a>"
    )
    if is_preview:
        caption = "👁️ <b>معاينة المنتج:</b>\n\n" + caption
    return caption, link


def product_photos(product):
    photos = list(product.get("photos") or [])
    if not photos and product.get("photo"):
        photos = [product["photo"]]
    return photos


def product_admin_card(p):
    active = p.get("is_active") is not False
    caption = (
        f"🆔 <b>ID: {p['id']}</b> | {esc(p['name'])}\n"
        f"💰 السعر: {p['price']} دج\n"
        f"📊 الحالة: {'✅ ظاهر' if active else '🚫 مخفي'}"
    )
    kb = Markup([
        [Btn("✏️ تعديل", callback_data=f"quick_edit_{p['id']}"),
         Btn("🚫 إخفاء" if active else "👁️ إظهار", callback_data=f"quick_hide_{p['id']}"),
         Btn("🗑️ حذف", callback_data=f"quick_delete_{p['id']}")],
        [Btn("📢 إعادة نشر في القناة", callback_data=f"republish_{p['id']}")],
    ])
    return caption, kb


# ═══════════════════════════════════════════
# الصور والنشر في القناة
# ═══════════════════════════════════════════
async def download_and_upload_image(context, file_id, retries=3):
    """تنزيل صورة من تلغرام وضغطها ورفعها إلى Supabase. يرمي استثناء عند الفشل"""
    last_error = None
    for attempt in range(1, retries + 1):
        stage = "تنزيل الصورة من تلغرام"
        try:
            tg_file = await context.bot.get_file(file_id)
            data = bytes(await tg_file.download_as_bytearray())
            stage = "ضغط الصورة"
            compressed = await run_db(compress_image, data, 800, 85)
            stage = "رفع الصورة إلى Supabase"
            url = await run_db(upload_image_to_supabase, compressed, f"product_{uuid.uuid4().hex[:10]}.jpg")
            if url:
                return url
            last_error = "لم يُرجع الرفع رابطاً (راجع رسالة فشل الرفع أعلاه)"
        except Exception as e:
            last_error = e
        logger.warning("محاولة %s/%s فشلت (المرحلة: %s): %r", attempt, retries, stage, last_error)
        if attempt < retries:
            await asyncio.sleep(2)
    raise RuntimeError(f"فشل رفع الصورة بعد {retries} محاولات: {last_error}")


async def delete_channel_messages(context, product):
    ids = product.get("message_ids") or ([product["message_id"]] if product.get("message_id") else [])
    if not ids:
        return
    channel_id = get_channel_id()
    for mid in ids:
        try:
            await context.bot.delete_message(chat_id=channel_id, message_id=mid)
        except TelegramError as e:
            logger.warning("تعذّر حذف رسالة القناة %s: %s", mid, e)


async def publish_product(context, product, photos=None):
    """ينشر المنتج في القناة (ويحذف منشوره القديم إن وُجد). يُرجع معرّفات الرسائل"""
    photos = (photos or product_photos(product))[:MAX_PHOTOS]
    if not photos:
        raise ValueError("لا توجد صور لهذا المنتج")

    caption, _ = build_caption(product["name"], product["price"], product.get("attributes"),
                               product.get("description", ""), product["id"])
    await delete_channel_messages(context, product)
    channel_id = get_channel_id()

    if len(photos) == 1:
        sent = await context.bot.send_photo(chat_id=channel_id, photo=photos[0], caption=caption, parse_mode="HTML")
        ids = [sent.message_id]
    else:
        media = [InputMediaPhoto(media=ph, caption=caption if i == 0 else None,
                                 parse_mode="HTML" if i == 0 else None) for i, ph in enumerate(photos)]
        sent = await context.bot.send_media_group(chat_id=channel_id, media=media)
        ids = [m.message_id for m in sent]

    await run_db(update_product, product["id"], {"message_id": ids[0], "message_ids": ids})
    return ids


async def refresh_channel_caption(context, product):
    """تحديث نص منشور القناة بعد تعديل المنتج"""
    if not product or not product.get("message_id"):
        return
    caption, _ = build_caption(product["name"], product["price"], product.get("attributes"),
                               product.get("description", ""), product["id"])
    try:
        await context.bot.edit_message_caption(
            chat_id=get_channel_id(), message_id=product["message_id"], caption=caption, parse_mode="HTML")
    except BadRequest as e:
        if "not modified" not in str(e).lower():
            logger.warning("فشل تحديث منشور القناة: %s", e)
    except Exception as e:
        logger.warning("فشل تحديث منشور القناة: %s", e)


async def discard_preview(context):
    """حذف صور معاينة لم تُنشر"""
    product = context.user_data.pop("preview_product", None)
    if product:
        await run_db(delete_images_by_urls, product.get("photos", []))


# ═══════════════════════════════════════════
# القائمة الرئيسية
# ═══════════════════════════════════════════
@admin_only
async def start_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = ReplyKeyboardMarkup([
        [KeyboardButton(BTN_ADD)],
        [KeyboardButton(BTN_LIST), KeyboardButton(BTN_SEARCH)],
        [KeyboardButton(BTN_STATS)],
        [KeyboardButton(BTN_HIDDEN)],
        [KeyboardButton(BTN_REPORT)],
        [KeyboardButton(BTN_DELETE), KeyboardButton(BTN_EDIT)],
        [KeyboardButton(BTN_PHOTOS), KeyboardButton(BTN_ORDERS)],
    ], resize_keyboard=True)
    await update.message.reply_text("أهلاً بكِ في لوحة تحكم المتجر 🌸\nاختاري ما تريدين:", reply_markup=keyboard)


@admin_only
async def handle_admin_buttons(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    action = SIMPLE_ACTIONS.get(text)
    if action:
        await action(update, context)
    elif text not in ALL_BUTTONS:  # أزرار المحادثات تلتقطها نقاط دخولها
        await update.message.reply_text("⚠️ الرجاء اختيار زر من القائمة.")


@admin_only
async def start_and_leave(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await discard_preview(context)
    context.user_data.clear()
    await start_admin(update, context)
    return ConversationHandler.END


@admin_only
async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await discard_preview(context)
    context.user_data.clear()
    await update.effective_message.reply_text("❌ تم الإلغاء.")
    return ConversationHandler.END


@admin_only
async def menu_interrupt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """ضغط زر من القائمة أثناء عملية جارية: نُلغي العملية ونُنفّذ الزر إن أمكن"""
    await discard_preview(context)
    context.user_data.clear()
    action = SIMPLE_ACTIONS.get(update.message.text)
    if action:
        await action(update, context)
    else:
        await update.message.reply_text("↩️ أُلغيت العملية السابقة. اضغطي الزر مرة أخرى للبدء.")
    return ConversationHandler.END


async def timeout_cleanup(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await discard_preview(context)
    context.user_data.clear()
    if update.effective_chat:
        await context.bot.send_message(chat_id=update.effective_chat.id, text="⏳ انتهت المهلة، أُلغيت العملية.")
    return ConversationHandler.END


# ═══════════════════════════════════════════
# إضافة منتج
# ═══════════════════════════════════════════
@admin_only
async def add_product_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await discard_preview(context)
    kb = [[Btn(info["name"], callback_data=f"cat_{cid}")] for cid, info in load_categories().items()]
    await update.effective_message.reply_text(
        "🛍️ <b>ما هو نوع المنتج الذي تريدين إضافته؟</b>\nاختاري القسم:",
        parse_mode="HTML", reply_markup=Markup(kb))
    return CHOOSE_CATEGORY


async def category_chosen(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    cat_id = query.data.replace("cat_", "")
    cats = load_categories()
    if cat_id not in cats:
        await query.edit_message_text("⚠️ قسم غير معروف.")
        return ConversationHandler.END
    context.user_data["new_product"] = {"category": cat_id, "attributes": {}, "photos": []}
    context.user_data["remaining_attrs"] = list(cats[cat_id].get("attributes", []))
    await query.edit_message_text("📸 ممتاز! الآن أرسلي صورة المنتج:")
    return ASK_PHOTO


async def get_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    product = context.user_data.get("new_product")
    if not product:
        return await session_expired(update)
    photos = product["photos"]
    if len(photos) >= MAX_PHOTOS:
        await update.message.reply_text(f"⚠️ وصلتِ للحد الأقصى ({MAX_PHOTOS} صور). اضغطي 'تم' للمتابعة.")
        return ASK_PHOTO
    photos.append(update.message.photo[-1].file_id)
    kb = Markup([[Btn("✅ تم، انتقل للخطوة التالية", callback_data="photos_done")]])
    await update.message.reply_text(
        f"📸 تم استلام الصورة ({len(photos)}/{MAX_PHOTOS}).\nأرسلي صورة أخرى، أو اضغطي 'تم' للمتابعة.",
        reply_markup=kb)
    return ASK_PHOTO


async def photo_expected(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("⚠️ الرجاء إرسال صورة.")
    return ASK_PHOTO


async def photos_done(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if not context.user_data.get("new_product", {}).get("photos"):
        await query.edit_message_text("⚠️ لم ترسلي أي صورة! أرسلي صورة أولاً.")
        return ASK_PHOTO
    await query.edit_message_text("✍️ ممتاز! الآن، ما هو اسم المنتج؟")
    return ASK_NAME


async def get_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    product = context.user_data.get("new_product")
    if not product:
        return await session_expired(update)
    name = update.message.text.strip()
    if not 2 <= len(name) <= 100:
        await update.message.reply_text("⚠️ الاسم يجب أن يكون بين 2 و100 حرف.")
        return ASK_NAME
    product["name"] = name
    await update.message.reply_text("💰 ما هو السعر؟ (أرقام فقط)")
    return ASK_PRICE


async def get_price(update: Update, context: ContextTypes.DEFAULT_TYPE):
    product = context.user_data.get("new_product")
    if not product:
        return await session_expired(update)
    price = parse_int(update.message.text, minimum=1)
    if price is None:
        await update.message.reply_text("⚠️ الرجاء إدخال رقم صحيح أكبر من صفر.")
        return ASK_PRICE
    product["price"] = price
    await update.message.reply_text(
        "💸 ما هو <b>سعر التكلفة</b>؟ (كم دفعتِ لشرائه؟) - أرقام فقط:", parse_mode="HTML")
    return ASK_COST_PRICE


async def ask_next_attr_or_desc(update: Update, context: ContextTypes.DEFAULT_TYPE):
    remaining = context.user_data.get("remaining_attrs", [])
    if remaining:
        await update.message.reply_text(ATTR_QUESTIONS.get(remaining[0], f"أدخلي قيمة «{remaining[0]}»:"))
        return ASK_DYNAMIC_ATTR
    await update.message.reply_text(f"📝 أضيفي وصفاً قصيراً للمنتج (حتى {MAX_DESC_LEN} حرف):")
    return ASK_DESC


async def get_cost_price(update: Update, context: ContextTypes.DEFAULT_TYPE):
    product = context.user_data.get("new_product")
    if not product:
        return await session_expired(update)
    cost = parse_int(update.message.text, minimum=0)
    if cost is None:
        await update.message.reply_text("⚠️ الرجاء إدخال رقم صحيح.")
        return ASK_COST_PRICE
    product["cost_price"] = cost
    if cost > product["price"]:
        await update.message.reply_text("ℹ️ ملاحظة: التكلفة أعلى من سعر البيع.")
    return await ask_next_attr_or_desc(update, context)


async def get_dynamic_attr(update: Update, context: ContextTypes.DEFAULT_TYPE):
    product = context.user_data.get("new_product")
    remaining = context.user_data.get("remaining_attrs", [])
    if not product:
        return await session_expired(update)
    if remaining:
        attr = remaining.pop(0)
        value = update.message.text.strip()
        if attr in LIST_ATTRS:
            value = [v.strip() for v in re.split(r"[,،\n]+", value) if v.strip()]
        product["attributes"][attr] = value
    return await ask_next_attr_or_desc(update, context)


async def get_desc(update: Update, context: ContextTypes.DEFAULT_TYPE):
    product = context.user_data.get("new_product")
    if not product:
        return await session_expired(update)
    desc = update.message.text.strip()
    if not desc or len(desc) > MAX_DESC_LEN:
        await update.message.reply_text(f"⚠️ الوصف يجب ألا يتجاوز {MAX_DESC_LEN} حرف.")
        return ASK_DESC
    product["description"] = desc

    status_msg = await update.message.reply_text("⏳ جاري رفع الصور، يرجى الانتظار...")
    urls, failed = [], 0
    for idx, file_id in enumerate(product["photos"], 1):
        try:
            urls.append(await download_and_upload_image(context, file_id))
        except Exception:
            logger.exception("فشل رفع الصورة %s", idx)
            failed += 1

    if not urls:
        await status_msg.edit_text("❌ فشل رفع جميع الصور. أعيدي إرسال الوصف لإعادة المحاولة (أو /cancel).")
        return ASK_DESC
    if failed:
        await update.message.reply_text(f"⚠️ تم رفع {len(urls)} من {len(product['photos'])} صورة.")

    context.user_data["preview_product"] = {
        "name": product["name"], "price": product["price"], "cost_price": product.get("cost_price", 0),
        "category": product["category"], "description": desc, "attributes": product["attributes"],
        "photo": urls[0], "photos": urls, "original_photos": product["photos"],
    }
    context.user_data.pop("new_product", None)
    context.user_data.pop("remaining_attrs", None)
    await status_msg.delete()
    await send_preview(update.message, context.user_data["preview_product"])
    return PREVIEW_PRODUCT


def preview_keyboard():
    return Markup([
        [Btn("✅ نشر في القناة", callback_data="preview_publish")],
        [Btn("✏️ تعديل الاسم", callback_data="preview_edit_name"),
         Btn("💰 تعديل السعر", callback_data="preview_edit_price")],
        [Btn("📝 تعديل الوصف", callback_data="preview_edit_desc")],
        [Btn("❌ إلغاء", callback_data="preview_cancel")],
    ])


async def send_preview(message, p):
    caption, _ = build_caption(p["name"], p["price"], p["attributes"], p["description"], 0, is_preview=True)
    await message.chat.send_photo(photo=p["photo"], caption=caption, parse_mode="HTML", reply_markup=preview_keyboard())
    extra = p["photos"][1:MAX_PHOTOS]
    if extra and not p.get("extra_shown"):
        try:
            await message.chat.send_media_group(media=[InputMediaPhoto(media=u) for u in extra])
            p["extra_shown"] = True
        except TelegramError as e:
            logger.warning("فشل عرض باقي الصور في المعاينة: %s", e)


async def preview_publish(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    p = context.user_data.get("preview_product")
    if not p:
        await query.edit_message_caption("⚠️ انتهت صلاحية المعاينة.")
        return ConversationHandler.END

    data = {
        "name": p["name"], "price": p["price"], "cost_price": p.get("cost_price", 0),
        "category": p["category"], "description": p["description"],
        "attributes": p["attributes"], "photo": p["photo"], "photos": p["photos"],
    }
    try:
        saved = await run_db(save_product, data)
        new_id = saved[0]["id"]
    except Exception as e:
        logger.exception("فشل حفظ المنتج")
        await query.edit_message_caption(f"⚠️ فشل حفظ المنتج: {e}")
        await discard_preview(context)
        return ConversationHandler.END

    context.user_data.pop("preview_product", None)  # الصور صارت ملكاً للمنتج المحفوظ
    product = {**data, "id": new_id}
    try:
        await publish_product(context, product, photos=p.get("original_photos") or p["photos"])
        await query.edit_message_caption(
            f"✅ <b>تم نشر المنتج بنجاح!</b>\n\n🆔 ID: {new_id}\n📦 {esc(p['name'])}", parse_mode="HTML")
    except Exception as e:
        logger.exception("فشل النشر في القناة")
        kb = Markup([[Btn("🔁 إعادة محاولة النشر", callback_data=f"republish_{new_id}")]])
        await query.edit_message_caption(f"⚠️ حُفظ المنتج برقم {new_id} لكن فشل النشر: {e}", reply_markup=kb)
    return ConversationHandler.END


async def preview_edit_field(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    field = query.data.replace("preview_edit_", "")
    context.user_data["preview_editing"] = field
    names = {"name": "الاسم الجديد", "price": "السعر الجديد (أرقام فقط)", "desc": "الوصف الجديد"}
    try:
        await query.edit_message_reply_markup(reply_markup=None)  # لا أزرار قديمة عالقة
    except BadRequest:
        pass
    kb = Markup([[Btn("🔙 رجوع للمعاينة", callback_data="preview_cancel_edit")]])
    await query.message.reply_text(
        f"✏️ أرسلي {names.get(field, 'القيمة')}:\n(أو /cancel لإلغاء المنتج بالكامل)", reply_markup=kb)
    return PREVIEW_PRODUCT


async def preview_apply_edit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    p, field = context.user_data.get("preview_product"), context.user_data.get("preview_editing")
    if not p:
        await update.message.reply_text("⚠️ انتهت صلاحية المعاينة.")
        return ConversationHandler.END
    if not field:
        await update.message.reply_text("⚠️ اختاري حقلاً للتعديل من أزرار المعاينة أولاً.")
        return PREVIEW_PRODUCT

    text = update.message.text.strip()
    if field == "price":
        value = parse_int(text, minimum=1)
        if value is None:
            await update.message.reply_text("⚠️ السعر يجب أن يكون رقماً أكبر من صفر.")
            return PREVIEW_PRODUCT
        p["price"] = value
    elif field == "name":
        p["name"] = text[:100]
    elif field == "desc":
        if len(text) > MAX_DESC_LEN:
            await update.message.reply_text(f"⚠️ الوصف يجب ألا يتجاوز {MAX_DESC_LEN} حرف.")
            return PREVIEW_PRODUCT
        p["description"] = text

    context.user_data.pop("preview_editing", None)
    await send_preview(update.message, p)
    return PREVIEW_PRODUCT


async def cancel_preview_edit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    context.user_data.pop("preview_editing", None)
    p = context.user_data.get("preview_product")
    if not p:
        await query.edit_message_text("⚠️ انتهت صلاحية المعاينة.")
        return ConversationHandler.END
    await query.message.delete()
    await send_preview(query.message, p)
    return PREVIEW_PRODUCT


async def preview_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await discard_preview(context)
    context.user_data.pop("preview_editing", None)
    await query.edit_message_caption("❌ تم إلغاء إضافة المنتج.")
    return ConversationHandler.END


# ═══════════════════════════════════════════
# عرض المنتجات والإحصائيات
# ═══════════════════════════════════════════
@admin_only
async def list_products(update: Update, context: ContextTypes.DEFAULT_TYPE):
    products = await run_db(load_products, True)
    if not products:
        await update.effective_message.reply_text("📭 لا توجد منتجات حالياً.")
        return
    lines = ["📦 <b>قائمة المنتجات:</b>\n"]
    for p in products:
        status = "🚫 مخفي" if p.get("is_active") is False else "✅ ظاهر"
        lines.append(f"🆔 <b>ID: {p['id']}</b> | {esc(p['name'])} | {status}")
        lines.append(f"   💰 {p['price']} دج | {esc(category_name(p.get('category', '')))}\n")
    await send_long(update.effective_message, "\n".join(lines), parse_mode="HTML")


@admin_only
async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    products = await run_db(load_products, True)
    if not products:
        await update.effective_message.reply_text("📊 لا توجد منتجات.")
        return
    counts = {}
    for p in products:
        cat = p.get("category", "other")
        counts[cat] = counts.get(cat, 0) + 1
    hidden = sum(1 for p in products if p.get("is_active") is False)
    lines = ["📊 <b>إحصائيات المتجر:</b>\n"]
    lines += [f"{esc(category_name(c))}: {n} منتج" for c, n in counts.items()]
    lines.append(f"\n📦 <b>الإجمالي: {len(products)} منتج</b> (منها {hidden} مخفي)")
    await update.effective_message.reply_text("\n".join(lines), parse_mode="HTML")


@admin_only
async def show_hidden_products(update: Update, context: ContextTypes.DEFAULT_TYPE):
    products = await run_db(load_products, True)
    hidden = [p for p in products if p.get("is_active") is False]
    if not hidden:
        await update.effective_message.reply_text("✨ لا توجد منتجات مخفية حالياً.")
        return
    await update.effective_message.reply_text(f"🚫 <b>المنتجات المخفية ({len(hidden)}):</b>", parse_mode="HTML")
    for p in hidden[:15]:
        caption, kb = product_admin_card(p)
        await update.effective_message.reply_text(caption, parse_mode="HTML", reply_markup=kb)


@admin_only
async def show_sales_report(update: Update, context: ContextTypes.DEFAULT_TYPE):
    s = await run_db(get_sales_statistics)
    if not s:
        await update.effective_message.reply_text("📭 لا توجد مبيعات حتى الآن.")
        return
    lines = [
        "📈 <b>تقرير المبيعات والأرباح:</b>\n",
        f"📦 <b>إجمالي الطلبات:</b> {s['total_orders']} طلب",
        f"✅ <b>المكتملة/المدفوعة:</b> {s['completed_orders']} طلب\n",
        f"💰 <b>الإيرادات:</b> {fmt_money(s['total_revenue'])} دج",
        f"💸 <b>التكلفة:</b> {fmt_money(s['total_cost'])} دج",
        f"📈 <b>صافي الربح:</b> {fmt_money(s['total_profit'])} دج\n",
    ]
    if s["top_products"]:
        lines.append("🔥 <b>الأكثر مبيعاً:</b>")
        lines += [f"🔹 {esc(name)}: {qty} قطعة" for name, qty in s["top_products"]]
    await update.effective_message.reply_text("\n".join(lines), parse_mode="HTML")


# ═══════════════════════════════════════════
# التعديل
# ═══════════════════════════════════════════
def edit_fields_keyboard():
    return Markup([
        [Btn("💰 تعديل السعر", callback_data="edit_price"), Btn("💸 تعديل التكلفة", callback_data="edit_cost")],
        [Btn("✍️ تعديل الاسم", callback_data="edit_name")],
        [Btn("📝 تعديل الوصف", callback_data="edit_desc")],
    ])


@admin_only
async def edit_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text("🛠️ أرسلي <b>ID</b> المنتج للتعديل:", parse_mode="HTML")
    return EDIT_ID


async def edit_get_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    p_id = parse_int(update.message.text, minimum=1)
    if p_id is None:
        await update.message.reply_text("⚠️ الرجاء إرسال رقم صحيح.")
        return EDIT_ID
    product = await run_db(get_product_by_id, p_id, True)
    if not product:
        await update.message.reply_text(f"⚠️ لم يتم العثور على منتج {p_id}.")
        return ConversationHandler.END
    context.user_data["edit_id"] = p_id
    await update.message.reply_text(
        f"✏️ تعديل: <b>{esc(product['name'])}</b>\nماذا تريدين أن تعدلي؟",
        parse_mode="HTML", reply_markup=edit_fields_keyboard())
    return EDIT_FIELD


@admin_only
async def edit_choose_field(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if not context.user_data.get("edit_id"):
        await query.message.reply_text("⌛ انتهت الجلسة. ابدئي من «✏️ تعديل منتج» أو من البحث.")
        return ConversationHandler.END
    context.user_data["edit_field"] = query.data
    await query.edit_message_text("✍️ أرسلي القيمة الجديدة:")
    return EDIT_VALUE


async def edit_save(update: Update, context: ContextTypes.DEFAULT_TYPE):
    p_id, field = context.user_data.get("edit_id"), context.user_data.get("edit_field")
    if not p_id or field not in EDIT_FIELDS:
        return await session_expired(update)

    column, kind, minimum = EDIT_FIELDS[field]
    text = update.message.text.strip()
    if kind == "int":
        value = parse_int(text, minimum=minimum)
        if value is None:
            await update.message.reply_text("⚠️ القيمة يجب أن تكون رقماً صحيحاً.")
            return EDIT_VALUE
    else:
        value = text
        if column == "description" and len(value) > MAX_DESC_LEN:
            await update.message.reply_text(f"⚠️ الوصف يجب ألا يتجاوز {MAX_DESC_LEN} حرف.")
            return EDIT_VALUE
        if column == "name" and not 2 <= len(value) <= 100:
            await update.message.reply_text("⚠️ الاسم يجب أن يكون بين 2 و100 حرف.")
            return EDIT_VALUE

    try:
        updated = await run_db(update_product, p_id, {column: value})
    except Exception as e:
        logger.exception("فشل التحديث")
        await update.message.reply_text(f"⚠️ فشل التحديث: {e}")
        return ConversationHandler.END
    if not updated:
        await update.message.reply_text(f"⚠️ لم يتم العثور على منتج {p_id}.")
        return ConversationHandler.END

    if column != "cost_price":
        await refresh_channel_caption(context, updated[0])
    await update.message.reply_text(f"✅ تم تعديل المنتج (ID: {p_id}).")
    return ConversationHandler.END


# ═══════════════════════════════════════════
# الحذف
# ═══════════════════════════════════════════
def delete_confirm_keyboard():
    return Markup([
        [Btn("✅ نعم، احذف", callback_data="confirm_delete_yes")],
        [Btn("❌ إلغاء", callback_data="confirm_delete_no")],
    ])


@admin_only
async def delete_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await list_products(update, context)
    await update.effective_message.reply_text("🗑️ أرسلي <b>ID</b> المنتج للحذف:", parse_mode="HTML")
    return DELETE_ID


async def delete_get_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    p_id = parse_int(update.message.text, minimum=1)
    if p_id is None:
        await update.message.reply_text("⚠️ الرجاء إرسال رقم صحيح.")
        return DELETE_ID
    product = await run_db(get_product_by_id, p_id, True)
    if not product:
        await update.message.reply_text(f"⚠️ لم يتم العثور على منتج {p_id}.")
        return ConversationHandler.END
    context.user_data["delete_id"] = p_id
    await update.message.reply_text(
        f"⚠️ هل أنتِ متأكدة من حذف <b>{esc(product['name'])}</b> (ID: {p_id})؟\n"
        "سيُحذف أيضاً منشوره من القناة وصوره.",
        parse_mode="HTML", reply_markup=delete_confirm_keyboard())
    return DELETE_CONFIRM


@admin_only
async def delete_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.data != "confirm_delete_yes":
        context.user_data.pop("delete_id", None)
        await query.edit_message_text("❌ تم الإلغاء.")
        return ConversationHandler.END

    p_id = context.user_data.pop("delete_id", None)
    if not p_id:
        await query.edit_message_text("⌛ انتهت الجلسة.")
        return ConversationHandler.END
    try:
        product = await run_db(get_product_by_id, p_id, True)
        if not product:
            await query.edit_message_text(f"⚠️ لم يتم العثور على منتج {p_id}.")
            return ConversationHandler.END
        await run_db(delete_product, p_id)
        await delete_channel_messages(context, product)
        await run_db(delete_images_by_urls, product_photos(product))
        await query.edit_message_text(f"✅ تم حذف المنتج (ID: {p_id}).")
    except Exception as e:
        logger.exception("فشل الحذف")
        await query.edit_message_text(f"⚠️ حدث خطأ: {e}")
    return ConversationHandler.END


# ═══════════════════════════════════════════
# البحث والإجراءات السريعة
# ═══════════════════════════════════════════
@admin_only
async def search_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text("🔍 أرسلي اسم المنتج للبحث:")
    return ASK_SEARCH_QUERY


async def search_execute(update: Update, context: ContextTypes.DEFAULT_TYPE):
    term = update.message.text.strip()
    if len(term) < 2:
        await update.message.reply_text("⚠️ أدخلي حرفين على الأقل.")
        return ASK_SEARCH_QUERY
    results = await run_db(search_products_by_name, term)
    if not results:
        await update.message.reply_text(f"📭 لا توجد منتجات تطابق '{term}'. جرّبي كلمة أخرى (أو /cancel):")
        return ASK_SEARCH_QUERY

    await update.message.reply_text(f"🔍 تم العثور على {len(results)} منتج.")
    for p in results[:10]:
        caption, kb = product_admin_card(p)
        if p.get("photo"):
            try:
                await update.message.reply_photo(photo=p["photo"], caption=caption, parse_mode="HTML", reply_markup=kb)
                continue
            except TelegramError as e:
                logger.warning("فشل عرض صورة المنتج %s: %s", p["id"], e)
        await update.message.reply_text(caption, parse_mode="HTML", reply_markup=kb)
    return ConversationHandler.END


@admin_only
async def handle_quick_actions(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    _, action, raw_id = query.data.split("_")
    p_id = int(raw_id)

    if action == "edit":
        await query.answer()
        context.user_data["edit_id"] = p_id
        await query.message.reply_text(f"🛠️ تعديل المنتج (ID: {p_id}):", reply_markup=edit_fields_keyboard())

    elif action == "delete":
        await query.answer()
        product = await run_db(get_product_by_id, p_id, True)
        if not product:
            await query.message.reply_text("⚠️ المنتج غير موجود.")
            return
        context.user_data["delete_id"] = p_id
        await query.message.reply_text(
            f"⚠️ حذف <b>{esc(product['name'])}</b> (ID: {p_id})؟",
            parse_mode="HTML", reply_markup=delete_confirm_keyboard())

    elif action == "hide":
        product = await run_db(get_product_by_id, p_id, True)
        if not product:
            await query.answer("⚠️ المنتج غير موجود.", show_alert=True)
            return
        new_active = product.get("is_active") is False  # المخفي يصير ظاهراً والعكس
        try:
            await run_db(set_product_active, p_id, new_active)
        except Exception as e:
            logger.exception("فشل تغيير الحالة")
            await query.answer(f"⚠️ فشل: {e}", show_alert=True)
            return
        await query.answer("✅ تم إظهار المنتج" if new_active else "✅ تم إخفاء المنتج")
        product["is_active"] = new_active
        caption, kb = product_admin_card(product)
        try:
            if query.message.photo:
                await query.edit_message_caption(caption=caption, parse_mode="HTML", reply_markup=kb)
            else:
                await query.edit_message_text(caption, parse_mode="HTML", reply_markup=kb)
        except BadRequest as e:
            if "not modified" not in str(e).lower():
                logger.warning("تعذّر تحديث بطاقة المنتج: %s", e)


@admin_only
async def republish(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """إعادة نشر منتج في القناة (يحذف المنشور القديم)"""
    query = update.callback_query
    await query.answer("⏳ جاري النشر...")
    p_id = int(query.data.replace("republish_", ""))
    product = await run_db(get_product_by_id, p_id, True)
    if not product:
        await query.message.reply_text("⚠️ المنتج غير موجود.")
        return
    try:
        await publish_product(context, product)
        await query.message.reply_text(f"✅ تم نشر المنتج (ID: {p_id}) في القناة.")
    except Exception as e:
        logger.exception("فشل إعادة النشر")
        await query.message.reply_text(f"⚠️ فشل النشر: {e}")


# ═══════════════════════════════════════════
# إضافة صور لمنتج موجود
# ═══════════════════════════════════════════
@admin_only
async def add_photos_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text("🖼️ أرسلي <b>ID</b> المنتج:", parse_mode="HTML")
    return ASK_PHOTOS_ID


async def add_photos_get_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    p_id = parse_int(update.message.text, minimum=1)
    if p_id is None:
        await update.message.reply_text("⚠️ الرجاء إرسال رقم صحيح.")
        return ASK_PHOTOS_ID
    product = await run_db(get_product_by_id, p_id, True)
    if not product:
        await update.message.reply_text(f"⚠️ لم يتم العثور على منتج {p_id}.")
        return ConversationHandler.END
    context.user_data["photo_product_id"] = p_id
    context.user_data["photo_list"] = product_photos(product)
    await update.message.reply_text(
        f"📸 لدى المنتج {len(context.user_data['photo_list'])} صورة.\nأرسلي الصور الجديدة، ثم /done للإنهاء.")
    return ASK_MORE_PHOTOS


async def add_more_photos(update: Update, context: ContextTypes.DEFAULT_TYPE):
    p_id, photos = context.user_data.get("photo_product_id"), context.user_data.get("photo_list")
    if not p_id or photos is None:
        return await session_expired(update)
    if len(photos) >= MAX_PHOTOS:
        await update.message.reply_text(f"⚠️ وصلتِ للحد الأقصى ({MAX_PHOTOS}). أرسلي /done.")
        return ASK_MORE_PHOTOS

    wait = await update.message.reply_text("⏳ جاري رفع الصورة...")
    try:
        url = await download_and_upload_image(context, update.message.photo[-1].file_id)
    except Exception as e:
        logger.exception("فشل رفع صورة إضافية")
        await wait.edit_text(f"⚠️ فشل رفع الصورة: {e}")
        return ASK_MORE_PHOTOS

    photos.append(url)
    try:
        await run_db(update_product, p_id, {"photos": photos, "photo": photos[0]})
    except Exception as e:
        photos.pop()
        await run_db(delete_images_by_urls, [url])
        await wait.edit_text(f"⚠️ فشل حفظ الصورة: {e}")
        return ASK_MORE_PHOTOS
    await wait.edit_text(f"✅ تم حفظ الصورة ({len(photos)}/{MAX_PHOTOS}).")
    return ASK_MORE_PHOTOS


async def add_photos_hint(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("⚠️ أرسلي صورة، أو /done للإنهاء.")
    return ASK_MORE_PHOTOS


async def add_photos_done(update: Update, context: ContextTypes.DEFAULT_TYPE):
    p_id = context.user_data.get("photo_product_id")
    if not p_id:
        return await session_expired(update)
    context.user_data.pop("photo_list", None)
    kb = Markup([
        [Btn("✅ نعم، انشر ألبوماً", callback_data=f"album_yes_{p_id}")],
        [Btn("❌ لا، احفظ فقط", callback_data=f"album_no_{p_id}")],
    ])
    await update.message.reply_text("⚠️ نشر ألبوم جديد سيحذف المنشور القديم من القناة. متابعة؟", reply_markup=kb)
    return ConversationHandler.END


@admin_only
async def handle_album_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    _, action, raw_id = query.data.split("_")
    if action == "no":
        await query.edit_message_text("✅ تم حفظ الصور.")
        return
    product = await run_db(get_product_by_id, int(raw_id), True)
    if not product:
        await query.edit_message_text("⚠️ المنتج غير موجود.")
        return
    try:
        await publish_product(context, product)
        await query.edit_message_text("✅ تم نشر الألبوم.")
    except Exception as e:
        logger.exception("فشل نشر الألبوم")
        await query.edit_message_text(f"⚠️ فشل نشر الألبوم: {e}")


# ═══════════════════════════════════════════
# الطلبات
# ═══════════════════════════════════════════
_customer_bot = None


def get_customer_bot():
    global _customer_bot
    token = os.getenv("BOT_TOKEN")
    if not token:
        return None
    if _customer_bot is None:
        _customer_bot = Bot(token=token, request=HTTPXRequest(connect_timeout=30.0, read_timeout=30.0))
    return _customer_bot


async def notify_customer(order, new_status):
    customer_id, bot = order.get("customer_id"), get_customer_bot()
    if not customer_id:
        return
    if not bot:
        logger.warning("BOT_TOKEN غير موجود، لن يصل إشعار للزبونة.")
        return
    line, _ = await run_db(get_order_summary, order)
    text = (
        f"🔔 <b>تحديث على طلبك رقم {esc(order.get('order_code', ''))}:</b>\n\n"
        f"📦 <b>المنتجات:</b> {esc(line)}\n"
        f"📊 <b>الحالة الجديدة:</b> {STATUS_EMOJI.get(new_status, '🕒')} <b>{esc(new_status)}</b>\n\n"
        "شكراً لتسوقك من متجرنا 🌸"
    )
    try:
        await bot.send_message(chat_id=customer_id, text=text, parse_mode="HTML")
    except TelegramError as e:
        logger.warning("فشل إرسال إشعار للزبونة %s: %s", customer_id, e)


async def render_orders(update: Update, context: ContextTypes.DEFAULT_TYPE, flt="all", page=0):
    orders = await run_db(get_all_orders)
    if flt == "pending":
        orders = [o for o in orders if (o.get("status") or "قيد المراجعة") == "قيد المراجعة"]

    toggle = Btn("📋 كل الطلبات", callback_data="ord_page_all_0") if flt == "pending" \
        else Btn("🕒 قيد المراجعة فقط", callback_data="ord_page_pending_0")
    if not orders:
        await edit_or_reply(update, "📭 لا توجد طلبات.", Markup([[toggle]]))
        return

    page = max(0, min(page, len(orders) - 1))
    order = orders[page]
    status = order.get("status") or "قيد المراجعة"
    line, total = await run_db(get_order_summary, order)

    note_line = f"📝 <b>ملاحظات الزبونة:</b> {esc(order['customer_note'])}\n" if order.get("customer_note") else ""
    text = (
        f"🆔 <b>رقم الطلب:</b> <code>{esc(order.get('order_code', 'غير متوفر'))}</code>\n"
        f"🛍️ <b>المنتجات:</b> {esc(line)}\n"
        f"👤 <b>الزبونة:</b> {esc(order.get('customer_name') or order.get('name') or 'غير معروف')}\n"
        f"📞 <b>الهاتف:</b> {esc(order.get('customer_phone') or order.get('phone') or 'غير معروف')}\n"
        f"📍 <b>العنوان:</b> {esc(order.get('customer_address') or order.get('address') or 'غير معروف')}\n"
        f"{note_line}"
        f"💰 <b>الإجمالي:</b> {esc(total)} دج\n"
        f"📊 <b>الحالة:</b> {STATUS_EMOJI.get(status, '🕒')} {esc(status)}\n\n"
        f"<i>الطلب {page + 1} من {len(orders)}</i>"
    )

    rows = []
    actions = NEXT_ACTIONS.get(status)
    if actions:
        rows.append([Btn(label, callback_data=f"ord_status_{code}_{order['id']}_{flt}_{page}") for label, code in actions])
    nav = []
    if page > 0:
        nav.append(Btn("⬅️ السابق", callback_data=f"ord_page_{flt}_{page - 1}"))
    if page < len(orders) - 1:
        nav.append(Btn("التالي ➡️", callback_data=f"ord_page_{flt}_{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([toggle])
    await edit_or_reply(update, text, Markup(rows))


@admin_only
async def list_orders(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await render_orders(update, context)


@admin_only
async def navigate_orders(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    _, _, flt, page = query.data.split("_")
    await render_orders(update, context, flt, int(page))


@admin_only
async def change_order_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    _, _, code, raw_id, flt, page = query.data.split("_")
    new_status = STATUS_CODES.get(code)
    if not new_status:
        await query.answer()
        return

    order = await run_db(get_order_by_id, int(raw_id))
    if not order:
        await query.answer("⚠️ لم يتم العثور على الطلب.", show_alert=True)
        return
    if not await run_db(update_order_status, int(raw_id), new_status):
        await query.answer("⚠️ فشل تحديث حالة الطلب.", show_alert=True)
        return

    await query.answer(f"✅ تم التحديث إلى: {new_status}")
    await render_orders(update, context, flt, int(page))
    if new_status != "مدفوع":
        await notify_customer(order, new_status)


# ═══════════════════════════════════════════
# الأخطاء
# ═══════════════════════════════════════════
async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("خطأ غير معالج", exc_info=context.error)
    if isinstance(update, Update) and update.effective_user and is_admin(update.effective_user.id):
        try:
            await context.bot.send_message(
                chat_id=update.effective_chat.id,
                text=f"⚠️ حدث خطأ: {type(context.error).__name__}. راجعي السجل (Logs).")
        except Exception:
            pass


# الأزرار التي لا تحتاج محادثة (تُستخدم أيضاً عند مقاطعة عملية جارية)
SIMPLE_ACTIONS = {
    BTN_LIST: list_products,
    BTN_STATS: stats,
    BTN_ORDERS: list_orders,
    BTN_REPORT: show_sales_report,
    BTN_HIDDEN: show_hidden_products,
}


# ═══════════════════════════════════════════
# التشغيل
# ═══════════════════════════════════════════
def btn_filter(label):
    return filters.Regex(f"^{re.escape(label)}$")


def common_fallbacks():
    return [
        CommandHandler("cancel", cancel),
        CommandHandler("start", start_and_leave),
        MessageHandler(filters.Regex(MENU_REGEX), menu_interrupt),
    ]


def timeout_state():
    return {ConversationHandler.TIMEOUT: [TypeHandler(Update, timeout_cleanup)]}


def build_app(webhook_mode: bool = False) -> Application:
    token = os.getenv("ADMIN_BOT_TOKEN")
    if not token:
        raise ValueError("⚠️ ADMIN_BOT_TOKEN غير موجود في متغيرات البيئة")
    if not ADMIN_IDS:
        logger.warning("ADMIN_ID غير معيّن! لن يُسمح لأحد باستخدام البوت.")
    if not os.getenv("CHANNEL_ID"):
        logger.warning("CHANNEL_ID غير معيّن! لن يعمل النشر في القناة.")
    if not os.getenv("BOT_TOKEN"):
        logger.warning("BOT_TOKEN غير معيّن! لن تصل إشعارات تحديث الطلبات للزبونات.")

    request = HTTPXRequest(connect_timeout=60.0, read_timeout=60.0, write_timeout=60.0,
                           pool_timeout=60.0, media_write_timeout=120.0)
    builder = Application.builder().token(token).request(request)
    # في main_all (webhook_mode=True) يسلّم الخادم الخارجي التحديثات، فلا حاجة لـ Updater
    builder = builder.updater(None) if webhook_mode else builder.get_updates_request(request)
    app = builder.build()
    app.add_error_handler(error_handler)

    # 1. إضافة منتج
    app.add_handler(ConversationHandler(
        entry_points=[CommandHandler("add", add_product_start), MessageHandler(btn_filter(BTN_ADD), add_product_start)],
        states={
            CHOOSE_CATEGORY: [CallbackQueryHandler(category_chosen, pattern=r"^cat_")],
            ASK_PHOTO: [
                MessageHandler(filters.PHOTO, get_photo),
                CallbackQueryHandler(photos_done, pattern=r"^photos_done$"),
                MessageHandler(TEXT, photo_expected),
            ],
            ASK_NAME: [MessageHandler(TEXT, get_name)],
            ASK_PRICE: [MessageHandler(TEXT, get_price)],
            ASK_COST_PRICE: [MessageHandler(TEXT, get_cost_price)],
            ASK_DYNAMIC_ATTR: [MessageHandler(TEXT, get_dynamic_attr)],
            ASK_DESC: [MessageHandler(TEXT, get_desc)],
            PREVIEW_PRODUCT: [
                CallbackQueryHandler(preview_publish, pattern=r"^preview_publish$"),
                CallbackQueryHandler(preview_edit_field, pattern=r"^preview_edit_"),
                CallbackQueryHandler(preview_cancel, pattern=r"^preview_cancel$"),
                CallbackQueryHandler(cancel_preview_edit, pattern=r"^preview_cancel_edit$"),
                MessageHandler(TEXT, preview_apply_edit),
            ],
            **timeout_state(),
        },
        fallbacks=common_fallbacks(), conversation_timeout=1800,
    ))

    # 2. تعديل منتج (نقطة دخول الأزرار تخدم التعديل السريع من البحث)
    app.add_handler(ConversationHandler(
        entry_points=[
            CommandHandler("edit", edit_start),
            MessageHandler(btn_filter(BTN_EDIT), edit_start),
            CallbackQueryHandler(edit_choose_field, pattern=r"^edit_(price|cost|name|desc)$"),
        ],
        states={
            EDIT_ID: [MessageHandler(TEXT, edit_get_id)],
            EDIT_FIELD: [CallbackQueryHandler(edit_choose_field, pattern=r"^edit_(price|cost|name|desc)$")],
            EDIT_VALUE: [MessageHandler(TEXT, edit_save)],
            **timeout_state(),
        },
        fallbacks=common_fallbacks(), conversation_timeout=900,
    ))

    # 3. حذف منتج
    app.add_handler(ConversationHandler(
        entry_points=[
            CommandHandler("delete", delete_start),
            MessageHandler(btn_filter(BTN_DELETE), delete_start),
            CallbackQueryHandler(delete_confirm, pattern=r"^confirm_delete_(yes|no)$"),
        ],
        states={
            DELETE_ID: [MessageHandler(TEXT, delete_get_id)],
            DELETE_CONFIRM: [CallbackQueryHandler(delete_confirm, pattern=r"^confirm_delete_(yes|no)$")],
            **timeout_state(),
        },
        fallbacks=common_fallbacks(), conversation_timeout=900,
    ))

    # 4. إضافة صور
    app.add_handler(ConversationHandler(
        entry_points=[CommandHandler("add_photos", add_photos_start), MessageHandler(btn_filter(BTN_PHOTOS), add_photos_start)],
        states={
            ASK_PHOTOS_ID: [MessageHandler(TEXT, add_photos_get_id)],
            ASK_MORE_PHOTOS: [
                MessageHandler(filters.PHOTO, add_more_photos),
                CommandHandler("done", add_photos_done),
                MessageHandler(TEXT, add_photos_hint),
            ],
            **timeout_state(),
        },
        fallbacks=common_fallbacks(), conversation_timeout=1800,
    ))

    # 5. البحث (قبل معالج الأزرار الثابتة)
    app.add_handler(ConversationHandler(
        entry_points=[CommandHandler("search", search_start), MessageHandler(btn_filter(BTN_SEARCH), search_start)],
        states={ASK_SEARCH_QUERY: [MessageHandler(TEXT, search_execute)], **timeout_state()},
        fallbacks=common_fallbacks(), conversation_timeout=600,
    ))

    # 6. أزرار مستقلة (تعمل دائماً حتى بعد انتهاء أي محادثة)
    app.add_handler(CallbackQueryHandler(handle_quick_actions, pattern=r"^quick_(edit|hide|delete)_\d+$"))
    app.add_handler(CallbackQueryHandler(republish, pattern=r"^republish_\d+$"))
    app.add_handler(CallbackQueryHandler(handle_album_choice, pattern=r"^album_(yes|no)_\d+$"))
    app.add_handler(CallbackQueryHandler(change_order_status, pattern=r"^ord_status_"))
    app.add_handler(CallbackQueryHandler(navigate_orders, pattern=r"^ord_page_"))

    # 7. الأوامر
    app.add_handler(CommandHandler("start", start_admin))
    app.add_handler(CommandHandler("list", list_products))
    app.add_handler(CommandHandler("stats", stats))
    app.add_handler(CommandHandler("hidden", show_hidden_products))
    app.add_handler(CommandHandler("orders", list_orders))
    app.add_handler(CommandHandler("report", show_sales_report))
    app.add_handler(CommandHandler("cancel", cancel))

    # 8. الأزرار الثابتة (آخر معالج نصي)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_admin_buttons))

    return app


def main():
    app = build_app()

    if os.environ.get("RENDER") and os.environ.get("WEBHOOK_URL"):
        port = int(os.environ.get("PORT", 8080))
        logger.info("بوت الإدارة يعمل في وضع Webhook على المنفذ %s", port)
        app.run_webhook(
            listen="0.0.0.0", port=port, url_path="admin_webhook",
            webhook_url=f"{os.environ['WEBHOOK_URL']}/admin_webhook",
            secret_token=os.getenv("ADMIN_WEBHOOK_SECRET") or None,
            drop_pending_updates=False,
        )
    else:
        logger.info("بوت الإدارة يعمل في وضع Polling (محلي)")
        app.run_polling()


if __name__ == "__main__":
    main()
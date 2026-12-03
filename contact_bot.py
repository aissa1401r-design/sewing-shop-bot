"""
بوت الدعم - متجر الفضائل
يستقبل رسائل الزبونات كتذاكر، ويرسلها لفريق الإدارة، ثم يوصل الردود.
"""

import asyncio
import html
import logging
import os
import re
import time

import httpx
from dotenv import load_dotenv
from postgrest.exceptions import APIError
from supabase import create_client
from telegram import Update
from telegram.error import Forbidden, TelegramError
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters
from telegram.request import HTTPXRequest

load_dotenv()
logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logger = logging.getLogger("contact_bot")

# ═══ الإعدادات (لا قيم افتراضية سرية داخل الكود) ═══
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")
if not SUPABASE_URL or not SUPABASE_KEY:
    raise ValueError("⚠️ SUPABASE_URL أو SUPABASE_KEY غير موجود")
supabase = create_client(SUPABASE_URL, SUPABASE_KEY)

_raw_admin_chat = os.getenv("ADMIN_CHAT_ID")
if not _raw_admin_chat:
    raise ValueError("⚠️ ADMIN_CHAT_ID غير موجود (الوجهة التي تصلها التذاكر)")
ADMIN_CHAT_ID = int(_raw_admin_chat.split(",")[0].strip())

# اختياري: إن حُدد، فهؤلاء فقط يستطيعون الرد على التذاكر داخل محادثة الإدارة
STAFF_IDS = {x.strip() for x in os.getenv("ADMIN_ID", "").split(",") if x.strip()}

MAX_LEN = 1500        # أقصى طول لرسالة الزبونة
COOLDOWN_SECONDS = 15  # أقل فاصل بين رسالتين من الزبونة نفسها
TICKET_RE = re.compile(r"تذكرة دعم جديدة #(\d+)")
_last_message_at: dict[int, float] = {}

MEDIA_FILTER = (filters.TEXT | filters.PHOTO | filters.Document.ALL | filters.VOICE | filters.VIDEO) & ~filters.COMMAND


def esc(value) -> str:
    return html.escape(str(value)) if value is not None else ""


# ═══ قاعدة البيانات (في خيوط منفصلة حتى لا يتجمد البوت) ═══
def with_retry(fn, attempts=3, delay=1.5):
    """يعيد المحاولة عند أخطاء الخادم المؤقتة (5xx) أو انقطاع الشبكة"""
    for i in range(1, attempts + 1):
        try:
            return fn()
        except APIError as e:
            if not str(getattr(e, "code", "")).startswith("5") or i == attempts:
                raise
            logger.warning("خطأ مؤقت من Supabase (%s)، محاولة %s/%s", e.code, i, attempts)
        except httpx.TransportError as e:
            if i == attempts:
                raise
            logger.warning("خطأ شبكة مؤقت (%s)، محاولة %s/%s", e.__class__.__name__, i, attempts)
        time.sleep(delay * i)

def _insert_ticket(user, text):
    data = with_retry(lambda: supabase.table("tickets").insert({
        "user_id": user.id,
        "user_name": user.first_name,
        "username": user.username or "لا يوجد",
        "message": text,
    }).execute().data)
    return data[0]["id"] if data else None


def _get_ticket_user(ticket_id):
    data = with_retry(lambda: supabase.table("tickets").select("user_id").eq("id", ticket_id).limit(1).execute().data)
    return data[0]["user_id"] if data else None


# ═══ الزبونة ═══
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != "private":
        return
    await update.message.reply_text(
        "👋 مرحباً بكِ في خدمة الدعم!\n\n"
        "اكتبي استفسارك أو شكواك هنا (ويمكنك إرفاق صورة)، وسنرد عليكِ في أقرب وقت.\n"
        "للاستفسار عن طلب، اذكري رقم الطلب."
    )


async def handle_customer_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg, user = update.message, update.effective_user
    text = msg.text or msg.caption or ""
    is_media = msg.text is None

    if len(text) > MAX_LEN:
        await msg.reply_text(f"⚠️ الرسالة طويلة جداً. اختصريها في حدود {MAX_LEN} حرف.")
        return

    now = time.monotonic()
    if now - _last_message_at.get(user.id, 0) < COOLDOWN_SECONDS:
        await msg.reply_text("⏳ رسالتكِ السابقة قيد المعالجة. انتظري قليلاً قبل إرسال أخرى.")
        return
    _last_message_at[user.id] = now

    try:
        ticket_id = await asyncio.to_thread(_insert_ticket, user, text or "(مرفق بدون نص)")
    except Exception:
        logger.exception("فشل حفظ التذكرة")
        await msg.reply_text("⚠️ تعذّر استلام رسالتكِ الآن. حاولي مجدداً بعد قليل.")
        return

    admin_text = (
        f"📩 <b>تذكرة دعم جديدة #{ticket_id}</b>\n\n"
        f"👤 من: {esc(user.first_name)} (@{esc(user.username or 'لا يوجد')})\n"
        f"🆔 ID: {user.id}\n\n"
        f"💬 الرسالة:\n{esc(text) if text else '(مرفق بدون نص)'}\n\n"
        "<i>للرد، قومي بالرد (Reply) على هذه الرسالة.</i>"
    )
    try:
        sent = await context.bot.send_message(chat_id=ADMIN_CHAT_ID, text=admin_text, parse_mode="HTML")
        if is_media:
            await msg.copy(chat_id=ADMIN_CHAT_ID, reply_to_message_id=sent.message_id)
    except TelegramError:
        logger.exception("فشل إيصال التذكرة #%s إلى الإدارة", ticket_id)
        await msg.reply_text("⚠️ تعذّر إيصال رسالتكِ للفريق الآن. حاولي مجدداً بعد قليل.")
        return

    await msg.reply_text(f"✅ تم استلام رسالتكِ! رقم التذكرة: #{ticket_id}")


# ═══ فريق الإدارة ═══
async def handle_staff_reply(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if STAFF_IDS and str(update.effective_user.id) not in STAFF_IDS:
        return

    replied = msg.reply_to_message
    if not replied or not replied.from_user or replied.from_user.id != context.bot.id:
        return

    # الرد قد يكون على رسالة التذكرة أو على المرفق المنسوخ تحتها
    match = None
    for source in (replied, replied.reply_to_message):
        if source:
            match = TICKET_RE.search(source.text or source.caption or "")
            if match:
                break
    if not match:
        return
    ticket_id = int(match.group(1))

    try:
        user_id = await asyncio.to_thread(_get_ticket_user, ticket_id)
    except Exception:
        logger.exception("فشل جلب التذكرة #%s", ticket_id)
        await msg.reply_text("⚠️ تعذّر الوصول لقاعدة البيانات الآن.")
        return
    if not user_id:
        await msg.reply_text(f"⚠️ التذكرة #{ticket_id} غير موجودة في قاعدة البيانات.")
        return

    header = f"📩 <b>رد من الدعم (تذكرة #{ticket_id}):</b>"
    try:
        if msg.text:
            await context.bot.send_message(chat_id=user_id, text=f"{header}\n\n{esc(msg.text)}", parse_mode="HTML")
        else:
            await context.bot.send_message(chat_id=user_id, text=header, parse_mode="HTML")
            await msg.copy(chat_id=user_id)
    except Forbidden:
        await msg.reply_text("⚠️ الزبونة أوقفت البوت أو حظرته، لا يمكن إيصال الرد.")
        return
    except TelegramError as e:
        logger.exception("فشل إرسال الرد للتذكرة #%s", ticket_id)
        await msg.reply_text(f"⚠️ فشل إرسال الرد: {e.__class__.__name__}")
        return

    await msg.reply_text(f"✅ تم إرسال الرد إلى الزبونة (تذكرة #{ticket_id}).")


async def route_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.id == ADMIN_CHAT_ID:
        await handle_staff_reply(update, context)
    elif chat.type == "private":
        await handle_customer_message(update, context)
    # أي مجموعة أخرى تُتجاهل


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("خطأ غير معالج", exc_info=context.error)


def main():
    token = os.getenv("CONTACT_BOT_TOKEN")
    if not token:
        raise ValueError("⚠️ CONTACT_BOT_TOKEN غير موجود")

    request = HTTPXRequest(connect_timeout=30.0, read_timeout=30.0)
    app = Application.builder().token(token).request(request).get_updates_request(request).build()
    app.add_error_handler(error_handler)

    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(MEDIA_FILTER, route_message))

    if os.environ.get("RENDER") and os.environ.get("WEBHOOK_URL"):
        port = int(os.environ.get("PORT", 8080))
        logger.info("بوت الدعم يعمل في وضع Webhook على المنفذ %s", port)
        app.run_webhook(
            listen="0.0.0.0", port=port, url_path="contact_webhook",
            webhook_url=f"{os.environ['WEBHOOK_URL']}/contact_webhook",
            secret_token=os.getenv("CONTACT_WEBHOOK_SECRET") or None,
            drop_pending_updates=False,
        )
    else:
        logger.info("بوت الدعم يعمل في وضع Polling (محلي)")
        app.run_polling()


if __name__ == "__main__":
    main()
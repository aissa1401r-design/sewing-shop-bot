"""
بوت تلجرام - متجر الخياطة
Sewing Shop Telegram Bot
"""

import json
import os
from database import load_products, save_order
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    ContextTypes, filters, ConversationHandler, MessageHandler
)
from telegram.request import HTTPXRequest

# ═══ الروابط الذكية (Smart Links) ═══
SMART_LINKS = {
    "jalabiya_red": "الجلابية الحمراء",
    "jalabiya_blue": "الجلابية الزرقاء",
    "silik": "قماش حرير",
    "perfum": "عطر الفانيليا"
}

# ═══ الحالات (States) ═══
ASK_NAME, ASK_PHONE, ASK_ADDRESS, CONFIRM, ASK_DYNAMIC_ATTR, ASK_TRACK_CODE = range(6)

# ═══ الروابط الثابتة ═══
CHANNEL_URL = "https://t.me/+Oxpv5bHOJFBlZmE0"
CONTACT_BOT_URL = "https://t.me/alfadail_support_bot" # رابط بوت الدعم المستقل

def load_token():
    token = os.getenv("BOT_TOKEN")
    if token:
        return token
    if os.path.exists(".env"):
        with open(".env", "r", encoding="utf-8") as f:
            for line in f:
                if line.strip().startswith("BOT_TOKEN="):
                    return line.strip().split("=", 1)[1].strip().strip('"')
    raise ValueError("⚠️ BOT_TOKEN غير موجود في متغيرات البيئة أو .env")

def get_main_keyboard():
    """بناء القائمة الرئيسية الموحدة"""
    categories = {}
    try:
        with open("products.json", "r", encoding="utf-8") as f:
            data = json.load(f)
            categories = data.get("categories", {})
    except FileNotFoundError:
        categories = {
            "jalabib": {"name": "👗 جلابيب"},
            "accessories": {"name": "💍 أكسسوارات"},
            "perfumes": {"name": "🧴 عطور"},
            "oils": {"name": "🌿 زيوت"},
            "home": {"name": "🏠 مستلزمات منزلية"},
            "other": {"name": "🛍️ آخر"}
        }

    keyboard = []
    row = []
    for cat_id, cat_info in categories.items():
        row.append(InlineKeyboardButton(cat_info["name"], callback_data=f"cat_{cat_id}"))
        if len(row) == 2:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)
    
    keyboard.append([InlineKeyboardButton("✨ عرض كل المنتجات", callback_data="all_products_0")])
    keyboard.append([InlineKeyboardButton("🛒 سلة المشتريات", callback_data="view_cart")]) # ✅ زر السلة
    keyboard.append([InlineKeyboardButton("📦 تتبع طلبي", callback_data="track_order")])
    keyboard.append([
        InlineKeyboardButton("🛍️ زيارة القناة", url=CHANNEL_URL),
        InlineKeyboardButton("📞 تواصل معنا", url=CONTACT_BOT_URL) # ✅ يفتح بوت الدعم
    ])
    return InlineKeyboardMarkup(keyboard)

# ═══ أوامر البوت ═══
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """الترحيب الأول"""
    args = context.args
    
    # ✅ تعريف اسم الزبونة في البداية (قبل أي استخدام)
    user_name = update.effective_user.first_name
    if not user_name:
        user_name = "عزيزتي"

    reply_markup = get_main_keyboard()

    if args:
        arg = args[0]
        product_name = None
        product_id = None
        
        if arg in SMART_LINKS:
            product_name = SMART_LINKS[arg]
        elif arg.startswith("product_"):
            try:
                product_id = int(arg.split("_")[1])
                products = load_products()
                for p in products:
                    if p.get("id") == product_id:
                        product_name = p["name"]
                        break
            except (ValueError, IndexError):
                pass
        
        if product_name and product_id:
            context.user_data['selected_product'] = product_name
            smart_keyboard = [
                [InlineKeyboardButton(f"🛒 اطلب {product_name} الان", callback_data=f"order_dyn_{product_id}")],
                [InlineKeyboardButton(f"👗 تصفح كل المنتجات", callback_data="back_home")]
            ]
            smart_markup = InlineKeyboardMarkup(smart_keyboard)

            await update.message.reply_text(
                f"أهلاً بكِ {user_name} 🌸\n"
                f"لاحظت إعجابك ب <b>{product_name}</b>\n"
                f"هل تودين طلبه الآن, أم تصفح المتجر؟",
                parse_mode="HTML",
                reply_markup=smart_markup
            )
            return

    # الرسالة الترحيبية الأساسية
    await update.message.reply_text(
        f"أهلاً بكِ {user_name} في متجر الخياطة اليدوية 🌸\n\n"
        "نحن نقدم لكِ أفضل المنتجات.\n"
        "اختر ما يهمكِ:",
        reply_markup=reply_markup
    )

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """معالجة النقرات"""
    query = update.callback_query
    await query.answer()

    if query.data == "ignore":
        return

    if query.data.startswith("order_dyn_"):
        return # نتركها لـ conv_handler

    if query.data == "back_home":
        reply_markup = get_main_keyboard()
        try:
            # ✅ إرسال رسالة جديدة بدلاً من تعديل الرسالة الحالية
            await query.message.reply_text(
                "أهلاً بك في متجر الخياطة العصرية 🌸\n\nاختر ما يهمك:",
                reply_markup=reply_markup
            )
            # اختياري: حذف أزرار الرسالة القديمة (الفاتورة) لكي لا يضغط عليها المستخدم مرة أخرى
            try:
                await query.edit_message_reply_markup(reply_markup=None)
            except Exception:
                pass
        except Exception as e:
            print(f"⚠️ فشل إرسال القائمة: {e}")
        return

    if query.data.startswith("cat_") or query.data.startswith("page_"):
        if query.data.startswith("cat_"):
            cat_id = query.data.replace("cat_", "")
            page = 0
        else:
            parts = query.data.split("_")
            cat_id = parts[1]
            page = int(parts[2])

        products = load_products()
        filtered_products = [p for p in products if p.get("category") == cat_id]
        
        ARABIC_CATEGORIES = {
            "jalabib": "👗 جلابيب", "accessories": "💍 أكسسوارات",
            "perfumes": "🧴 عطور", "oils": "🌿 زيوت",
            "home": "🏠 مستلزمات منزلية", "other": "🛍️ آخر"
        }
        cat_name = ARABIC_CATEGORIES.get(cat_id, cat_id)

        if not filtered_products:
            await query.edit_message_text(f"لا توجد منتجات حالياً في قسم {cat_name}.")
            return

        p = filtered_products[page]
        photo_id = p.get("photo")
        caption = f"<b>{p['name']}</b>\n\n"
        caption += f"💰 السعر: {p['price']} دج\n"
        
        ARABIC_NAMES = {
            "colors": "🎨 الألوان", "sizes": "📏 المقاسات", 
            "volume": "🧴 السعة", "weight": "⚖️ الوزن", "details": "📝 التفاصيل"
        }
        for k, v in p.get('attributes', {}).items():
            arabic_name = ARABIC_NAMES.get(k, k)
            if isinstance(v, list):
                v = "، ".join([str(item).strip() for item in v])
            caption += f"{arabic_name}: {v}\n"
        caption += f"\n<i>{p.get('description', '')}</i>"
        
        keyboard = [
            [InlineKeyboardButton("🛒 اطلب الآن", callback_data=f"order_dyn_{p['id']}")],
            [InlineKeyboardButton("➕ أضيفي للسلة", callback_data=f"add_to_cart_{p['id']}")] # ✅ زر الإضافة للسلة
        ]
        
        nav_row = []
        if page > 0:
            nav_row.append(InlineKeyboardButton("⬅️ السابق", callback_data=f"page_{cat_id}_{page-1}"))
        nav_row.append(InlineKeyboardButton(f"{page+1}/{len(filtered_products)}", callback_data="ignore"))
        if page < len(filtered_products) - 1:
            nav_row.append(InlineKeyboardButton("التالي ➡️", callback_data=f"page_{cat_id}_{page+1}"))
        
        if nav_row:
            keyboard.append(nav_row)
        keyboard.append([InlineKeyboardButton("⬅️ رجوع للأقسام", callback_data="back_home")])

        reply_markup = InlineKeyboardMarkup(keyboard)

        try:
            if photo_id:
                await query.edit_message_media(media=InputMediaPhoto(media=photo_id, caption=caption, parse_mode="HTML"), reply_markup=reply_markup)
            else:
                await query.edit_message_text(caption, parse_mode="HTML", reply_markup=reply_markup)
        except Exception as e:
            print(f"⚠️ فشل تعديل الرسالة: {e}")
            try:
                if photo_id:
                    await query.message.reply_photo(photo=photo_id, caption=caption, parse_mode="HTML", reply_markup=reply_markup)
                else:
                    await query.message.reply_text(caption, parse_mode="HTML", reply_markup=reply_markup)
            except Exception as e2:
                print(f"⚠️ فشل إرسال رسالة جديدة: {e2}")

    elif query.data.startswith("all_products_"):
        page = int(query.data.split("_")[-1])
        products = load_products()
        if not products:
            await query.edit_message_text("📭 لا توجد منتجات حالياً في المتجر.")
            return

        if page < 0: page = 0
        elif page >= len(products): page = len(products) - 1

        p = products[page]
        photo_id = p.get("photo")
        caption = f"<b>{p['name']}</b>\n\n"
        caption += f"💰 السعر: {p['price']} دج\n"
        
        ARABIC_NAMES = {
            "colors": "🎨 الألوان", "sizes": "📏 المقاسات", 
            "volume": "🧴 السعة", "weight": "⚖️ الوزن", "details": "📝 التفاصيل"
        }
        for k, v in p.get('attributes', {}).items():
            arabic_name = ARABIC_NAMES.get(k, k)
            if isinstance(v, list):
                v = "، ".join([str(item).strip() for item in v])
            caption += f"{arabic_name}: {v}\n"
        caption += f"\n<i>{p.get('description', '')}</i>"
        
        keyboard = [
            [InlineKeyboardButton("🛒 اطلب الآن", callback_data=f"order_dyn_{p['id']}")],
            [InlineKeyboardButton("➕ أضيفي للسلة", callback_data=f"add_to_cart_{p['id']}")] # ✅ زر الإضافة للسلة
        ]
        
        nav_row = []
        if page > 0: nav_row.append(InlineKeyboardButton("⬅️ السابق", callback_data=f"all_products_{page-1}"))
        nav_row.append(InlineKeyboardButton(f"{page+1}/{len(products)}", callback_data="ignore"))
        if page < len(products) - 1: nav_row.append(InlineKeyboardButton("التالي ➡️", callback_data=f"all_products_{page+1}"))
            
        if nav_row: keyboard.append(nav_row)
        keyboard.append([InlineKeyboardButton("⬅️ رجوع للأقسام", callback_data="back_home")])

        reply_markup = InlineKeyboardMarkup(keyboard)

        try:
            if photo_id:
                await query.edit_message_media(media=InputMediaPhoto(media=photo_id, caption=caption, parse_mode="HTML"), reply_markup=reply_markup)
            else:
                await query.edit_message_text(caption, parse_mode="HTML", reply_markup=reply_markup)
        except Exception as e:
            print(f"⚠️ فشل تعديل الرسالة: {e}")
            try:
                if photo_id:
                    await query.message.reply_photo(photo=photo_id, caption=caption, parse_mode="HTML", reply_markup=reply_markup)
                else:
                    await query.message.reply_text(caption, parse_mode="HTML", reply_markup=reply_markup)
            except Exception as e2:
                print(f"⚠️ فشل إرسال رسالة جديدة: {e2}")

# ═══ استمارة الطلب ═══
async def order_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if query.data == "checkout_cart":
        cart = context.user_data.get('cart', [])
        if not cart:
            await query.answer("سلتك فارغة!", show_alert=True)
            return
        
        # ✅ إصلاح: إنشاء قاموس order الأساسي
        context.user_data['order'] = {'product': 'طلب من السلة'}
        
        total = sum(item['price'] * item['quantity'] for item in cart)
        context.user_data['checkout_total'] = total
        await query.edit_message_text(
            f"📝 ممتاز! لنبدأ طلبك.\n\n"
            f"💰 <b>الإجمالي: {total} دج</b>\n\n"
            f"ما هو <b>اسمك الكامل</b>؟", 
            parse_mode="HTML"
        )
        return ASK_NAME

    selected_product = context.user_data.get('selected_product')
    product_id_from_callback = None
    
    if query.data.startswith("order_dyn_"):
        product_id_from_callback = int(query.data.replace("order_dyn_", ""))
        
    data = load_products()
    product_obj = None
    
    for p in data:
        if (product_id_from_callback and p.get("id") == product_id_from_callback) or \
           (not product_id_from_callback and p.get("name") == selected_product):
            product_obj = p
            selected_product = p["name"]
            break

    if not selected_product:
        selected_product = 'منتج غير محدد'
        
    context.user_data['selected_product'] = selected_product
    context.user_data['order'] = {'product': selected_product}
            
    context.user_data['remaining_attrs'] = []
    if product_obj:
        attrs = product_obj.get("attributes", {})
        for k, v in attrs.items():
            if isinstance(v, list) and v:
                context.user_data['remaining_attrs'].append({'key': k, 'options': v})
    
    if context.user_data['remaining_attrs']:
        attr_data = context.user_data['remaining_attrs'].pop(0)
        context.user_data['current_attr_key'] = attr_data['key']
        
        keyboard = []
        for option in attr_data['options']:
            keyboard.append([InlineKeyboardButton(option, callback_data=f"attr_{option}")])
            
        ARABIC_NAMES = {"colors": "اللون", "sizes": "المقاس", "volume": "السعة"}
        display_name = ARABIC_NAMES.get(attr_data['key'], attr_data['key'])
        text = f"📝 ممتاز! لنبدأ طلبك لـ <b>{selected_product}</b>.\n\nاختر <b>{display_name}</b>:"
        
        if query.message.photo:
            await query.edit_message_caption(caption=text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(keyboard))
        else:
            await query.edit_message_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(keyboard))
        return ASK_DYNAMIC_ATTR
    else:
        text = "📝 ممتاز! لنبدأ طلبك.\n\nما هو <b>اسمك الكامل</b>؟"
        if query.message.photo:
            await query.edit_message_caption(caption=text, parse_mode="HTML")
        else:
            await query.edit_message_text(text, parse_mode="HTML")
        return ASK_NAME
   
async def get_dynamic_attr(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    selected_value = query.data.replace("attr_", "")
    attr_key = context.user_data.get('current_attr_key')
    
    ARABIC_NAMES = {"colors": "اللون", "sizes": "المقاس", "volume": "السعة"}
    display_key = ARABIC_NAMES.get(attr_key, attr_key)
    context.user_data['order'][display_key] = selected_value
    
    if context.user_data['remaining_attrs']:
        attr_data = context.user_data['remaining_attrs'].pop(0)
        context.user_data['current_attr_key'] = attr_data['key']
        
        keyboard = []
        for option in attr_data['options']:
            keyboard.append([InlineKeyboardButton(option, callback_data=f"attr_{option}")])
            
        display_name = ARABIC_NAMES.get(attr_data['key'], attr_data['key'])
        await query.edit_message_text(f"اختر <b>{display_name}</b>:", parse_mode="HTML", reply_markup=InlineKeyboardMarkup(keyboard))
        return ASK_DYNAMIC_ATTR
    else:
        await query.edit_message_text("📝 رائع! الآن، ما هو <b>اسمك الكامل</b>؟", parse_mode="HTML")
        return ASK_NAME

async def get_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['order']['name'] = update.message.text
    await update.message.reply_text("📞 جيد! الآن، ما هو <b>رقم هاتفك</b>؟", parse_mode="HTML")
    return ASK_PHONE

async def get_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['order']['phone'] = update.message.text
    await update.message.reply_text("📍 رائع! الآن، ما هو <b>عنوانك بالتفصيل</b> (الولاية، البلدية، الشارع)؟", parse_mode="HTML")
    return ASK_ADDRESS

async def get_address(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['order']['address'] = update.message.text
    order = context.user_data['order']
    cart = context.user_data.get('cart', [])
    
    summary = f"<b>ملخص طلبك:</b>\n\n"
    
    # ✅ إذا كان الطلب من السلة، نعرض المنتجات
    if cart:
        total = 0
        for item in cart:
            item_total = item['price'] * item['quantity']
            total += item_total
            summary += f"▪️ {item['name']} (x{item['quantity']}) - {item_total} دج\n"
        summary += f"\n💰 <b>الإجمالي: {total} دج</b>\n\n"
    else:
        # طلب مباشر (منتج واحد)
        summary += f"📦 المنتج: {order.get('product', 'غير محدد')}\n"
        if 'اللون' in order: summary += f"🎨 اللون: {order['اللون']}\n"
        if 'المقاس' in order: summary += f"📏 المقاس: {order['المقاس']}\n"
        if 'السعة' in order: summary += f"🧴 السعة: {order['السعة']}\n"
        summary += "\n"

    summary += f"👤 الاسم: {order.get('name')}\n"
    summary += f"📞 الهاتف: {order.get('phone')}\n"
    summary += f"📍 العنوان: {order.get('address')}\n\n"
    summary += "هل تؤكدين الطلب؟"

    keyboard = [
        [InlineKeyboardButton("✅ نعم, تأكيد", callback_data="confirm_yes")],
        [InlineKeyboardButton("❌ إلغاء", callback_data="confirm_no")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.message.reply_text(summary, parse_mode="HTML", reply_markup=reply_markup)
    return CONFIRM
    
async def confirm_order(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if query.data == "confirm_yes":
        order = context.user_data.get('order', {})
        cart = context.user_data.get('cart', [])
        
        # ═══ الحالة 1: الطلب من السلة ═══
        if cart:
            customer_info = {
                "id": query.from_user.id,
                "name": order.get('name'),
                "phone": order.get('phone'),
                "address": order.get('address'),
                "username": query.from_user.username or "لا يوجد"
            }
            total = context.user_data.get('checkout_total', 0)
            
            # استدعاء دالة الحفظ الخاصة بالسلة
            from database import save_order_with_items
            saved_order = save_order_with_items(customer_info, cart, total)
            
            order_code = "غير متوفر"
            if saved_order and len(saved_order) > 0:
                order_code = saved_order[0].get('order_code', 'غير متوفر')
                
            receipt = f"✅ <b>تم استلام طلبك بنجاح!</b>\n"
            receipt += f"📦 <b>عدد المنتجات:</b> {len(cart)}\n"
            receipt += f"💰 <b>الإجمالي:</b> {total} دج\n\n"
            receipt += f"👤 <b>الاسم:</b> {order.get('name')}\n"
            receipt += f"📞 <b>الهاتف:</b> {order.get('phone')}\n"
            receipt += f"📍 <b>العنوان:</b> {order.get('address')}\n\n"
            receipt += f"🆔 <b>رقم طلبك:</b> <code>{order_code}</code>"
            
            # إرسال الإشعار للإدارة
            admin_message = f"🔔 <b>طلب جديد (سلة)</b>\n\n"
            admin_message += f"🆔 <b>رقم الطلب:</b> <code>{order_code}</code>\n"
            admin_message += f"📦 <b>المنتجات:</b>\n"
            for item in cart:
                admin_message += f"  - {item['name']} (x{item['quantity']})\n"
            admin_message += f"💰 <b>الإجمالي:</b> {total} دج\n"
            admin_message += f"👤 الاسم: {order.get('name')}\n"
            admin_message += f"📞 الهاتف: {order.get('phone')}\n"
            admin_message += f"📍 العنوان: {order.get('address')}\n"
            admin_message += f"🆔 حساب الزبونة: @{query.from_user.username or 'لا يوجد'}"
            
            # مسح السلة بعد الطلب
            context.user_data['cart'] = []

        # ═══ الحالة 2: الطلب المباشر (منتج واحد) ═══
        else:
            product_price = "غير محدد"
            try:
                products = load_products()
                p = next((item for item in products if item["name"] == order.get('product')), None)
                if p: product_price = f"{p['price']} دج"
            except: pass

            order_data = {
                "product": order.get('product'),
                "color": order.get('اللون', ''),
                "size": order.get('المقاس', ''),
                "volume": order.get('السعة', ''),
                "customer_name": order.get('name'),
                "customer_phone": order.get('phone'),
                "customer_address": order.get('address'),
                "customer_username": query.from_user.username or "لا يوجد",
                "customer_id": query.from_user.id,
                "total_price": int(product_price.replace(" دج", "")) if isinstance(product_price, str) and "دج" in product_price else 0 # ✅ إضافة الإجمالي
            }
            
            saved_order = save_order(order_data)
            order_code = "غير متوفر"
            if saved_order and len(saved_order) > 0:
                order_code = saved_order[0].get('order_code', 'غير متوفر')

            receipt = f"✅ <b>تم استلام طلبك بنجاح!</b>\n"
            receipt += f"📦 <b>المنتج:</b> {order.get('product', 'غير محدد')}\n"
            receipt += f"💰 <b>السعر:</b> {product_price}\n"
            if 'اللون' in order: receipt += f"🎨 <b>اللون:</b> {order['اللون']}\n"
            if 'المقاس' in order: receipt += f"📏 <b>المقاس:</b> {order['المقاس']}\n"
            receipt += f"👤 <b>الاسم:</b> {order.get('name')}\n"
            receipt += f"📞 <b>الهاتف:</b> {order.get('phone')}\n"
            receipt += f"📍 <b>العنوان:</b> {order.get('address')}\n\n"
            receipt += f"🆔 <b>رقم طلبك:</b> <code>{order_code}</code>"

            # إرسال الإشعار للإدارة
            admin_message = f"🔔 <b>طلب جديد (مباشر)</b>\n\n"
            admin_message += f"🆔 <b>رقم الطلب:</b> <code>{order_code}</code>\n"
            admin_message += f"📦 <b>المنتج:</b> {order.get('product')}\n"
            admin_message += f"👤 الاسم: {order.get('name')}\n"
            admin_message += f"📞 الهاتف: {order.get('phone')}\n"
            admin_message += f"📍 العنوان: {order.get('address')}\n"
            admin_message += f"🆔 حساب الزبونة: @{query.from_user.username or 'لا يوجد'}"

        # ═══ إرسال الفاتورة للزبونة ═══
        track_keyboard = [
            [InlineKeyboardButton("📦 تتبع طلبي الآن", callback_data=f"track_order_{order_code}")],
            [InlineKeyboardButton("🏠 العودة للرئيسية", callback_data="back_home")]
        ]
        
        await query.edit_message_text(
            receipt + f"\n\n<i>(احتفظي بهذا الرقم لتتبع طلبك)</i>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(track_keyboard)
        )
                
        # ═══ إرسال الإشعار للمجموعة ═══
        admin_id = os.getenv("ADMIN_CHAT_ID")
        if admin_id:
            try:
                await context.bot.send_message(chat_id=int(admin_id), text=admin_message, parse_mode="HTML")
            except Exception as e:
                print(f"⚠️ فشل إرسال الإشعار: {e}")

        return ConversationHandler.END

    else:
        await query.edit_message_text("❌ تم إلغاء الطلب. يمكنك التجول في المتجر.", parse_mode="HTML")
        return ConversationHandler.END

async def ask_for_track_code(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await query.edit_message_text(
        "📦 يرجى إرسال <b>رقم الطلب</b> الخاص بك (مثال: ORD-171234567):\n"
        "(أو أرسلي /start للإلغاء)",
        parse_mode="HTML"
    )
    return ASK_TRACK_CODE

async def get_track_code(update: Update, context: ContextTypes.DEFAULT_TYPE):
    order_code = update.message.text.strip().upper()
    
    from database import get_order_by_code
    order = get_order_by_code(order_code)
    
    if not order:
        await update.message.reply_text(
            f"❌ لم يتم العثور على طلب برقم: <code>{order_code}</code>\n"
            f"تأكدي من الرقم وحاولي مرة أخرى، أو أرسلي /start للعودة للقائمة.",
            parse_mode="HTML"
        )
        return ASK_TRACK_CODE
    
    status = order.get('status', 'قيد المراجعة')
    product_name = order.get('product_name') or order.get('product', 'غير معروف')
    customer_name = order.get('customer_name') or order.get('name', 'غير معروف')
    
    status_emoji = "🕒"
    if status == "تم الشحن": status_emoji = "🚚"
    elif status == "مكتمل": status_emoji = "✅"
    elif status == "ملغي": status_emoji = "❌"
    
    text = (
        f"📦 <b>تفاصيل طلبك:</b>\n\n"
        f"🆔 رقم الطلب: <code>{order_code}</code>\n"
        f"🛍️ المنتج: {product_name}\n"
        f"👤 الاسم: {customer_name}\n"
        f"📊 الحالة: {status_emoji} <b>{status}</b>\n\n"
        f"للعودة للرئيسية أرسلي /start"
    )
    
    await update.message.reply_text(text, parse_mode="HTML")
    return ConversationHandler.END

async def track_order_direct(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    order_code = query.data.replace("track_order_", "").strip().upper()
    
    from database import get_order_by_code
    order = get_order_by_code(order_code)
    
    if not order:
        await query.edit_message_text(
            f"❌ لم يتم العثور على طلب برقم: <code>{order_code}</code>\n"
            f"تأكدي من الرقم أو أرسلي /start.",
            parse_mode="HTML"
        )
        return
    
    status = order.get('status', 'قيد المراجعة')
    product_name = order.get('product_name') or order.get('product', 'غير معروف')
    customer_name = order.get('customer_name') or order.get('name', 'غير معروف')
    
    status_emoji = "🕒"
    if status == "تم الشحن": status_emoji = "🚚"
    elif status == "مكتمل": status_emoji = "✅"
    elif status == "ملغي": status_emoji = "❌"
    
    text = (
        f"📦 <b>تفاصيل طلبك:</b>\n\n"
        f"🆔 رقم الطلب: <code>{order_code}</code>\n"
        f"🛍️ المنتج: {product_name}\n"
        f"👤 الاسم: {customer_name}\n"
        f"📊 الحالة: {status_emoji} <b>{status}</b>\n\n"
        f"للعودة للرئيسية أرسلي /start"
    )
    
    await query.edit_message_text(text, parse_mode="HTML")

# ═══ إدارة السلة ═══
async def add_to_cart(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer("✅ تمت الإضافة للسلة!")
    
    product_id = int(query.data.replace("add_to_cart_", ""))
    products = load_products()
    product = next((p for p in products if p["id"] == product_id), None)
    
    if not product:
        await query.message.reply_text("⚠️ لم يتم العثور على المنتج.")
        return
        
    if 'cart' not in context.user_data:
        context.user_data['cart'] = []
        
    # إضافة المنتج (أو زيادة الكمية إذا كان موجوداً)
    existing_item = next((item for item in context.user_data['cart'] if item['id'] == product_id), None)
    if existing_item:
        existing_item['quantity'] += 1
    else:
        context.user_data['cart'].append({
            "id": product['id'],
            "name": product['name'],
            "price": product['price'],
            "quantity": 1
        })
        
    # (اختياري) إرسال رسالة تأكيد سريعة
    await query.message.reply_text(f"✅ تمت إضافة <b>{product['name']}</b> إلى السلة.", parse_mode="HTML")

async def view_cart(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    cart = context.user_data.get('cart', [])
    if not cart:
        await query.edit_message_text("🛒 سلتك فارغة حالياً. تصفحي المنتجات وأضيفي ما يعجبك!")
        return
        
    text = "🛒 <b>سلة مشترياتك:</b>\n\n"
    total = 0
    keyboard = []
    
    for item in cart:
        item_total = item['price'] * item['quantity']
        total += item_total
        text += f"▪️ {item['name']} (x{item['quantity']}) - {item_total} دج\n"
        # زر لحذف المنتج
        keyboard.append([InlineKeyboardButton(f"❌ حذف {item['name']}", callback_data=f"remove_from_cart_{item['id']}")])
        
    text += f"\n💰 <b>الإجمالي: {total} دج</b>"
    
    keyboard.append([InlineKeyboardButton("✅ إتمام الطلب", callback_data="checkout_cart")])
    keyboard.append([InlineKeyboardButton("⬅️ رجوع للأقسام", callback_data="back_home")])
    
    await query.edit_message_text(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(keyboard))

async def remove_from_cart(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer("🗑️ تم الحذف")
    
    product_id = int(query.data.replace("remove_from_cart_", ""))
    cart = context.user_data.get('cart', [])
    
    context.user_data['cart'] = [item for item in cart if item['id'] != product_id]
    await view_cart(update, context) # إعادة عرض السلة المحدثة

def main():
    token = load_token()
    
    request = HTTPXRequest(
        connect_timeout=30.0, read_timeout=30.0,
        write_timeout=30.0, pool_timeout=30.0,
    )
    
    app = Application.builder().token(token).request(request).get_updates_request(request).build()
    
    admin_id = os.getenv("ADMIN_CHAT_ID")
    if not admin_id:
        print("⚠️ تحذير: ADMIN_CHAT_ID غير معين. لن تصل إشعارات الطلبات!")

    app.add_handler(CommandHandler("start", start))
    
    conv_handler = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(order_start, pattern="^order_start$"),
            CallbackQueryHandler(order_start, pattern="^order_start_red$"),
            CallbackQueryHandler(order_start, pattern="^order_dyn_.*"),
            CallbackQueryHandler(order_start, pattern="^checkout_cart$"),  # ✅ السطر الجديد
            CallbackQueryHandler(ask_for_track_code, pattern="^track_order$"),
            CallbackQueryHandler(track_order_direct, pattern="^track_order_")
        ],
        states={
            ASK_DYNAMIC_ATTR: [CallbackQueryHandler(get_dynamic_attr, pattern="^attr_.*")],
            ASK_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_name)],
            ASK_PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_phone)],
            ASK_ADDRESS: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_address)],
            CONFIRM: [CallbackQueryHandler(confirm_order, pattern="^confirm_")],
            ASK_TRACK_CODE: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_track_code)]
        },
        fallbacks=[CommandHandler("start", start)],
        conversation_timeout=300,
        per_message=False        
    )

    app.add_handler(conv_handler)
    
    # ✅ إضافة معالجات السلة
    app.add_handler(CallbackQueryHandler(add_to_cart, pattern="^add_to_cart_"))
    app.add_handler(CallbackQueryHandler(view_cart, pattern="^view_cart$"))
    app.add_handler(CallbackQueryHandler(remove_from_cart, pattern="^remove_from_cart_"))
    app.add_handler(CallbackQueryHandler(button_handler))

    is_render = os.environ.get("RENDER") is not None
    webhook_url = os.environ.get("WEBHOOK_URL")

    if is_render and webhook_url:
        port = int(os.environ.get("PORT", 8080))
        print(f"🚀 تشغيل البوت في وضع Webhook على المنفذ {port}")
        app.run_webhook(
            listen="0.0.0.0", port=port,
            url_path="webhook", webhook_url=f"{webhook_url}/webhook",
            drop_pending_updates=True
        )
    else:
        print("🤖 تشغيل البوت في وضع Polling (محلي)")
        app.run_polling()

if __name__ == "__main__":
    main()
"""
طبقة قاعدة البيانات (Supabase) - متجر الفضائل
مشتركة بين بوت الزبائن وبوت الإدارة.
"""

import os
import uuid
import asyncio
from collections import defaultdict
from datetime import datetime, timezone
from io import BytesIO

from dotenv import load_dotenv
from PIL import Image
from supabase import create_client, Client

load_dotenv()

_url = os.getenv("SUPABASE_URL")
_key = os.getenv("SUPABASE_KEY")
if not _url or not _key:
    raise ValueError("⚠️ SUPABASE_URL أو SUPABASE_KEY غير موجود في متغيرات البيئة")

supabase: Client = create_client(_url, _key)

PRODUCTS_BUCKET = "products"
REVENUE_STATUSES = ("مكتمل", "مدفوع")


# ═══════════════════════════════════════════
# أدوات مساعدة
# ═══════════════════════════════════════════
async def run_db(func, *args, **kwargs):
    """تشغيل أي دالة من هذا الملف دون تجميد حلقة الأحداث.
    مثال: products = await run_db(load_products)
    """
    return await asyncio.to_thread(func, *args, **kwargs)


def _new_order_code() -> str:
    """رقم طلب فريد وغير قابل للتخمين"""
    return f"ORD-{uuid.uuid4().hex[:8].upper()}"


# ═══════════════════════════════════════════
# المنتجات
# ═══════════════════════════════════════════
def load_products(include_hidden=False):
    """تحميل المنتجات مرتبة بالـ id (ترتيب ثابت للتصفح)"""
    try:
        query = supabase.table("products").select("*")
        if not include_hidden:
            query = query.eq("is_active", True)
        return query.order("id").execute().data or []
    except Exception as e:
        print(f"⚠️ فشل جلب المنتجات: {e}")
        return []


def get_product_by_id(product_id, include_hidden=False):
    """جلب منتج واحد بالـ id"""
    try:
        query = supabase.table("products").select("*").eq("id", product_id)
        if not include_hidden:
            query = query.eq("is_active", True)
        data = query.limit(1).execute().data
        return data[0] if data else None
    except Exception as e:
        print(f"⚠️ فشل جلب المنتج {product_id}: {e}")
        return None


def save_product(product_data):
    """حفظ منتج جديد (يرمي الاستثناء عند الفشل ليعالجه البوت)"""
    clean_data = {k: v for k, v in product_data.items() if v is not None}
    clean_data.setdefault("is_active", True)
    return supabase.table("products").insert(clean_data).execute().data


def update_product(product_id, update_data):
    """تحديث منتج موجود"""
    return supabase.table("products").update(update_data).eq("id", product_id).execute().data


def set_product_active(product_id, active: bool):
    """إظهار/إخفاء منتج"""
    return update_product(product_id, {"is_active": active})


def delete_product(product_id):
    """حذف منتج"""
    return supabase.table("products").delete().eq("id", product_id).execute().data


def search_products_by_name(search_term):
    """بحث جزئي بالاسم (يشمل المخفية ليتمكن المدير من إظهارها)"""
    try:
        term = search_term.strip().replace("%", "").replace("_", " ")
        if not term:
            return []
        return (
            supabase.table("products").select("*")
            .ilike("name", f"%{term}%").order("id").limit(20).execute().data
        ) or []
    except Exception as e:
        print(f"⚠️ خطأ في البحث عن المنتجات: {e}")
        return []


def update_message_ids(product_id, message_ids):
    """تحديث قائمة message_ids لمنتج"""
    try:
        supabase.table("products").update({"message_ids": message_ids}).eq("id", product_id).execute()
    except Exception as e:
        print(f"⚠️ فشل تحديث message_ids: {e}")


# ═══════════════════════════════════════════
# الصور
# ═══════════════════════════════════════════
def compress_image(image_bytes, max_width=800, quality=85):
    """ضغط الصورة وتصغير عرضها"""
    try:
        image = Image.open(BytesIO(image_bytes))
        if image.width > max_width:
            ratio = max_width / image.width
            image = image.resize((max_width, int(image.height * ratio)), Image.Resampling.LANCZOS)
        output = BytesIO()
        image.convert("RGB").save(output, format="JPEG", quality=quality, optimize=True)
        return output.getvalue()
    except Exception as e:
        print(f"⚠️ فشل ضغط الصورة: {e}")
        return image_bytes


def upload_image_to_supabase(image_bytes, file_name, bucket=PRODUCTS_BUCKET):
    """رفع صورة وإرجاع رابطها العام (None عند الفشل)"""
    try:
        supabase.storage.from_(bucket).upload(
            file_name, image_bytes,
            {"content-type": "image/jpeg", "upsert": "true"},
        )
        return supabase.storage.from_(bucket).get_public_url(file_name)
    except Exception as e:
        print(f"⚠️ فشل رفع الصورة: {e}")
        return None


def delete_images_by_urls(urls, bucket=PRODUCTS_BUCKET):
    """حذف صور من التخزين انطلاقاً من روابطها العامة"""
    try:
        names = [u.split("?")[0].rstrip("/").split("/")[-1] for u in urls if u and u.startswith("http")]
        if names:
            supabase.storage.from_(bucket).remove(names)
        return True
    except Exception as e:
        print(f"⚠️ فشل حذف الصور: {e}")
        return False


# ═══════════════════════════════════════════
# السلة (محفوظة في قاعدة البيانات لتنجو من نوم Render)
# ═══════════════════════════════════════════
def get_cart(user_id):
    try:
        data = supabase.table("carts").select("items").eq("user_id", user_id).limit(1).execute().data
        return data[0]["items"] if data and data[0].get("items") else []
    except Exception as e:
        print(f"⚠️ فشل جلب السلة: {e}")
        return []


def save_cart(user_id, items):
    try:
        supabase.table("carts").upsert(
            {"user_id": user_id, "items": items, "updated_at": datetime.now(timezone.utc).isoformat()},
            on_conflict="user_id",
        ).execute()
        return True
    except Exception as e:
        print(f"⚠️ فشل حفظ السلة: {e}")
        return False


def clear_cart(user_id):
    try:
        supabase.table("carts").delete().eq("user_id", user_id).execute()
        return True
    except Exception as e:
        print(f"⚠️ فشل مسح السلة: {e}")
        return False


# ═══════════════════════════════════════════
# الطلبات
# ═══════════════════════════════════════════
def save_order(order_data):
    """حفظ طلب مباشر (منتج واحد). يُرجع قائمة بالسجل المحفوظ أو None"""
    try:
        data = dict(order_data)
        data["order_code"] = _new_order_code()
        data["status"] = "قيد المراجعة"
        response = supabase.table("orders").insert(data).execute()
        return response.data or None
    except Exception as e:
        print(f"⚠️ خطأ في حفظ الطلب: {e}")
        return None


def save_order_with_items(customer_info, cart_items, total_price):
    """حفظ طلب سلة مع عناصره. عند فشل العناصر يُحذف رأس الطلب (لا طلبات يتيمة)"""
    order_id = None
    try:
        order_data = {
            "customer_id": customer_info["id"],
            "customer_name": customer_info["name"],
            "customer_phone": customer_info["phone"],
            "customer_address": customer_info["address"],
            "customer_username": customer_info.get("username", "لا يوجد"),
            "total_price": total_price,
            "status": "قيد المراجعة",
            "order_code": _new_order_code(),
        }
        order_response = supabase.table("orders").insert(order_data).execute()
        if not order_response.data:
            return None
        order_id = order_response.data[0]["id"]

        items = [{
            "order_id": order_id,
            "product_id": item.get("id"),
            "product_name": item.get("name"),
            "price": item.get("price"),
            "quantity": int(item.get("quantity", 1)),
            "color": item.get("color") or item.get("اللون", ""),
            "size": item.get("size") or item.get("المقاس", ""),
            "volume": item.get("volume") or item.get("السعة", ""),
        } for item in cart_items]

        supabase.table("order_items").insert(items).execute()
        return order_response.data

    except Exception as e:
        print(f"⚠️ خطأ في حفظ الطلب مع السلة: {e}")
        if order_id:
            try:
                supabase.table("orders").delete().eq("id", order_id).execute()
            except Exception as e2:
                print(f"⚠️ فشل التراجع عن الطلب {order_id}: {e2}")
        return None


def get_order_by_code(order_code):
    """جلب طلب برقم التتبع"""
    try:
        data = (
            supabase.table("orders").select("*")
            .eq("order_code", order_code.strip().upper()).limit(1).execute().data
        )
        return data[0] if data else None
    except Exception as e:
        print(f"⚠️ خطأ في جلب الطلب: {e}")
        return None


def get_order_by_id(order_id):
    try:
        data = supabase.table("orders").select("*").eq("id", order_id).limit(1).execute().data
        return data[0] if data else None
    except Exception as e:
        print(f"⚠️ خطأ في جلب الطلب {order_id}: {e}")
        return None


def get_all_orders():
    """جميع الطلبات من الأحدث"""
    try:
        return supabase.table("orders").select("*").order("created_at", desc=True).execute().data or []
    except Exception as e:
        print(f"⚠️ خطأ في جلب الطلبات: {e}")
        return []


# توافق مع الاسم القديم
get_orders = get_all_orders


def get_order_items(order_id):
    """عناصر طلب واحد"""
    try:
        return supabase.table("order_items").select("*").eq("order_id", order_id).execute().data or []
    except Exception as e:
        print(f"⚠️ خطأ في جلب عناصر الطلب {order_id}: {e}")
        return []


def get_order_summary(order):
    """نص المنتجات + الإجمالي لطلب (يعمل للطلب المباشر وطلب السلة)
    يُرجع: (product_line, total_price)
    """
    items = get_order_items(order["id"])
    if items:
        line = "، ".join(f"{i.get('product_name', 'غير معروف')} ×{i.get('quantity', 1)}" for i in items)
        total = order.get("total_price") or sum(
            float(i.get("price") or 0) * int(i.get("quantity") or 1) for i in items
        )
    else:
        line = order.get("product_name") or order.get("product") or "غير معروف"
        total = order.get("total_price") or order.get("product_price") or "غير محدد"
    return line, total


def update_order_status(order_id, new_status):
    """تحديث حالة طلب (يُرجع البيانات أو None)"""
    try:
        data = supabase.table("orders").update({"status": new_status}).eq("id", order_id).execute().data
        return data or None
    except Exception as e:
        print(f"⚠️ خطأ في تحديث حالة الطلب: {e}")
        return None


# ═══════════════════════════════════════════
# الإحصائيات
# ═══════════════════════════════════════════
def get_sales_statistics():
    """إيرادات/تكلفة/أرباح الطلبات المكتملة والمدفوعة (قديمة وجديدة)"""
    try:
        orders = supabase.table("orders").select("*").execute().data or []
        if not orders:
            return None

        items_by_order = defaultdict(list)
        for it in supabase.table("order_items").select("*").execute().data or []:
            items_by_order[it["order_id"]].append(it)

        products = supabase.table("products").select("id, name, cost_price").execute().data or []
        cost_by_id = {p["id"]: float(p.get("cost_price") or 0) for p in products}
        cost_by_name = {p["name"]: float(p.get("cost_price") or 0) for p in products}

        total_revenue = total_cost = 0.0
        completed_orders = 0
        product_sales = defaultdict(int)

        for order in orders:
            if order.get("status") not in REVENUE_STATUSES:
                continue
            completed_orders += 1

            revenue = float(order.get("total_price") or order.get("product_price") or 0)
            items = items_by_order.get(order["id"], [])

            if items:
                if revenue == 0:
                    revenue = sum(float(i.get("price") or 0) * int(i.get("quantity") or 1) for i in items)
                for i in items:
                    qty = int(i.get("quantity") or 1)
                    name = i.get("product_name") or "غير معروف"
                    cost = cost_by_id.get(i.get("product_id")) or cost_by_name.get(name) or 0.0
                    total_cost += cost * qty
                    product_sales[name] += qty
            else:
                name = order.get("product") or order.get("product_name") or "غير معروف"
                cost = cost_by_id.get(order.get("product_id")) or cost_by_name.get(name) or 0.0
                total_cost += cost
                product_sales[name] += 1

            total_revenue += revenue

        top_products = sorted(product_sales.items(), key=lambda x: x[1], reverse=True)[:5]
        return {
            "total_orders": len(orders),
            "completed_orders": completed_orders,
            "total_revenue": total_revenue,
            "total_cost": total_cost,
            "total_profit": total_revenue - total_cost,
            "top_products": top_products,
        }
    except Exception as e:
        print(f"⚠️ خطأ في حساب الإحصائيات: {e}")
        return None
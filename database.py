import os
from supabase import create_client, Client
from dotenv import load_dotenv
import requests
from PIL import Image
from io import BytesIO

load_dotenv()

url: str = os.getenv("SUPABASE_URL")
key: str = os.getenv("SUPABASE_KEY")
supabase: Client = create_client(url, key)

def load_products(include_hidden=False):
    """تحميل المنتجات من Supabase"""
    try:
        query = supabase.table("products").select("*")
        # ✅ إذا لم نطلب إظهار المخفي، نجلب النشط فقط
        if not include_hidden:
            query = query.eq("is_active", True)
        response = query.execute()
        return response.data
    except Exception as e:
        print(f"⚠️ فشل جلب المنتجات: {e}")
        return []
        
def save_product(product_data):
    """حفظ منتج جديد"""
    # إزالة الحقول الفارغة لتجنب أخطاء Supabase
    clean_data = {k: v for k, v in product_data.items() if v is not None}
    response = supabase.table("products").insert(clean_data).execute()
    return response.data

def update_product(product_id, update_data):
    """تحديث منتج موجود"""
    response = supabase.table("products").update(update_data).eq("id", product_id).execute()
    return response.data

def delete_product(product_id):
    """حذف منتج"""
    response = supabase.table("products").delete().eq("id", product_id).execute()
    return response.data

def get_orders():
    """عرض الطلبات"""
    response = supabase.table("orders").select("*").order("created_at", desc=True).execute()
    return response.data

def save_order(order_data):
    """حفظ طلب جديد في قاعدة البيانات"""
    try:
        # توليد رقم طلب فريد
        import datetime
        order_code = f"ORD-{int(datetime.datetime.now().timestamp())}"
        
        # إضافة رقم الطلب إلى البيانات
        order_data["order_code"] = order_code
        # إضافة الحالة الافتراضية
        order_data["status"] = "قيد المراجعة"
        
        # الحفظ في Supabase وإرجاع النتيجة
        response = supabase.table("orders").insert(order_data).execute()
        
        # ✅ هذا السطر هو الأهم: إرجاع البيانات المحفوظة
        if response.data:
            return response.data
        return None
        
    except Exception as e:
        print(f"⚠️ خطأ في حفظ الطلب: {e}")
        return None

def upload_image_to_supabase(image_bytes, file_name, bucket="products"):
    """رفع صورة (كبايتات) إلى Supabase Storage وإرجاع رابطها العام"""
    try:
        # رفع الصورة
        supabase.storage.from_(bucket).upload(
            file_name,
            image_bytes,
            {"content-type": "image/jpeg"}
        )
        # الحصول على الرابط العام
        return supabase.storage.from_(bucket).get_public_url(file_name)
    except Exception as e:
        print(f"⚠️ فشل رفع الصورة: {e}")
        return None

def compress_image(image_bytes, max_width=800, quality=85):
    """ضغط الصورة: تصغير العرض إلى max_width (إذا كانت أكبر) وتقليل الجودة"""
    try:
        image = Image.open(BytesIO(image_bytes))
        if image.width > max_width:
            ratio = max_width / image.width
            new_size = (max_width, int(image.height * ratio))
            image = image.resize(new_size, Image.Resampling.LANCZOS)
        output = BytesIO()
        image.convert("RGB").save(output, format="JPEG", quality=quality)
        return output.getvalue()
    except Exception as e:
        print(f"⚠️ فشل ضغط الصورة: {e}")
        return image_bytes  # إرجاع الأصلية إذا فشل الضغط

def update_message_ids(product_id, message_ids):
    """تحديث قائمة message_ids لمنتج"""
    try:
        supabase.table("products").update({"message_ids": message_ids}).eq("id", product_id).execute()
    except Exception as e:
        print(f"⚠️ فشل تحديث message_ids: {e}")

def search_products_by_name(search_term):
    """البحث عن منتجات بالاسم (يبحث عن أي تطابق جزئي)"""
    try:
        # استخدام ilike للبحث غير الحساس لحالة الأحرف
        response = supabase.table("products").select("*").ilike("name", f"%{search_term}%").execute()
        return response.data
    except Exception as e:
        print(f"⚠️ خطأ في البحث عن المنتجات: {e}")
        return []

def get_order_by_code(order_code):
    """جلب طلب برقم التتبع"""
    try:
        # نبحث عن الرقم مع تجاهل المسافات وحالة الأحرف
        response = supabase.table("orders").select("*").eq("order_code", order_code.strip().upper()).execute()
        if response.data:
            return response.data[0]
        return None
    except Exception as e:
        print(f"⚠️ خطأ في جلب الطلب: {e}")
        return None

def get_all_orders():
    """جلب جميع الطلبات مرتبة من الأحدث"""
    try:
        response = supabase.table("orders").select("*").order("created_at", desc=True).execute()
        return response.data
    except Exception as e:
        print(f"⚠️ خطأ في جلب الطلبات: {e}")
        return []

def update_order_status(order_id, new_status):
    """تحديث حالة طلب معين"""
    try:
        response = supabase.table("orders").update({"status": new_status}).eq("id", order_id).execute()
        return response.data
    except Exception as e:
        print(f"⚠️ خطأ في تحديث حالة الطلب: {e}")
        return None

def save_order_with_items(customer_info, cart_items, total_price):
    """حفظ طلب جديد مع عناصر السلة"""
    try:
        # 1. حفظ رأس الطلب (بيانات الزبونة والإجمالي)
        order_data = {
            "customer_id": customer_info["id"],
            "customer_name": customer_info["name"],
            "customer_phone": customer_info["phone"],
            "customer_address": customer_info["address"],
            "customer_username": customer_info.get("username", "لا يوجد"),
            "total_price": total_price,
            "status": "قيد المراجعة"
        }
        
        # توليد رقم طلب فريد
        import datetime
        order_code = f"ORD-{int(datetime.datetime.now().timestamp())}"
        order_data["order_code"] = order_code
        
        # حفظ الطلب
        order_response = supabase.table("orders").insert(order_data).execute()
        if not order_response.data:
            return None
            
        order_id = order_response.data[0]['id']
        
        # 2. حفظ عناصر السلة
        items_to_insert = []
        for item in cart_items:
            items_to_insert.append({
                "order_id": order_id,
                "product_id": item.get("id"),
                "product_name": item.get("name"),
                "price": item.get("price"),
                "color": item.get("اللون", ""),
                "size": item.get("المقاس", ""),
                "volume": item.get("السعة", "")
            })
            
        supabase.table("order_items").insert(items_to_insert).execute()
        
        return order_response.data # نرجع بيانات الطلب (لأخذ order_code)
        
    except Exception as e:
        print(f"⚠️ خطأ في حفظ الطلب مع السلة: {e}")
        return None

def get_sales_statistics():
    """حساب إحصائيات المبيعات والأرباح (نسخة شاملة للطلبات القديمة والجديدة)"""
    try:
        # 1. جلب البيانات
        orders = supabase.table("orders").select("*").execute().data
        order_items = supabase.table("order_items").select("*").execute().data
        products = supabase.table("products").select("id, name, cost_price").execute().data
        
        if not orders:
            return None
            
        # إنشاء قاموس للتكلفة
        cost_by_id = {p['id']: float(p.get('cost_price') or 0) for p in products}
        cost_by_name = {p['name']: float(p.get('cost_price') or 0) for p in products}
        
        total_revenue = 0.0
        total_cost = 0.0
        total_orders = len(orders)
        completed_orders = sum(1 for o in orders if o.get('status') in ['مكتمل', 'مدفوع'])        
        product_sales = {}
        
        for order in orders:
            if order.get('status') not in ['مدفوع', 'مكتمل']:
                continue
                
            # 1. حساب الإيرادات (من total_price أو من السعر المحفوظ)
            order_revenue = float(order.get('total_price') or order.get('product_price') or 0)
            
            # 2. البحث عن عناصر الطلب في order_items (للطلبات الجديدة)
            items = [i for i in order_items if i['order_id'] == order['id']]
            
            if items:
                # ✅ الطلبات الجديدة (التي تحتوي على سلة)
                if order_revenue == 0:
                    order_revenue = sum(float(i.get('price') or 0) * int(i.get('quantity') or 1) for i in items)
                
                for item in items:
                    qty = int(item.get('quantity') or 1)
                    p_id = item.get('product_id')
                    p_name = item.get('product_name', 'غير معروف')
                    
                    cost = cost_by_id.get(p_id) or cost_by_name.get(p_name) or 0.0
                    total_cost += (cost * qty)
                    
                    product_sales[p_name] = product_sales.get(p_name, 0) + qty
            else:
                # ✅ الطلبات القديمة (التي لا تحتوي على سلة، تعتمد على حقل product في orders)
                p_name = order.get('product', 'غير معروف')
                p_id = order.get('product_id') # إذا كان موجوداً
                
                # محاولة جلب التكلفة
                cost = 0.0
                if p_id and p_id in cost_by_id:
                    cost = cost_by_id[p_id]
                elif p_name in cost_by_name:
                    cost = cost_by_name[p_name]
                
                total_cost += cost
                product_sales[p_name] = product_sales.get(p_name, 0) + 1
                
            total_revenue += order_revenue

        total_profit = total_revenue - total_cost
        top_products = sorted(product_sales.items(), key=lambda x: x[1], reverse=True)[:5]
        
        return {
            "total_orders": total_orders,
            "completed_orders": completed_orders,
            "total_revenue": total_revenue,
            "total_cost": total_cost,
            "total_profit": total_profit,
            "top_products": top_products
        }
    except Exception as e:
        print(f"⚠️ خطأ في حساب الإحصائيات: {e}")
        return None
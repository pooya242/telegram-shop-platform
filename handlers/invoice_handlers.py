import logging
import os
import re
from datetime import datetime

from sqlalchemy import or_
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from database.db import get_session, invoice_number_lock
from database.models import Customer, DiscountType, Invoice, InvoiceItem, InvoiceStatus, PaymentStatus, Setting
from utils.invoice_file import generate_invoice_pdf
from handlers.product_handlers import get_product_list, deduct_stock
from handlers.core_handlers import home_button_handler

logger = logging.getLogger(__name__)

CB = "inv_new_"

(
    CUSTOMER_SEARCH,
    CUSTOMER_REG_NAME,
    CUSTOMER_REG_PHONE,
    CUSTOMER_REG_TELEGRAM_ID,
    CUSTOMER_SELECT,
    ITEM_NAME,
    ITEM_QTY,
    ITEM_PRICE,
    ITEM_MORE,
    SHIPPING_COST,
    DISCOUNT_TYPE,
    DISCOUNT_VALUE,
    PREVIEW_CONFIRM,
) = range(100, 113)


def _reset_invoice_data(context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.pop("inv_customer_id", None)
    context.user_data.pop("inv_items", None)
    context.user_data.pop("inv_shipping_cost", None)
    context.user_data.pop("inv_discount_type", None)
    context.user_data.pop("inv_discount_value", None)
    context.user_data.pop("inv_current_item", None)
    context.user_data.pop("reg_flow", None)
    context.user_data.pop("reg_name", None)


def _generate_invoice_number(session) -> str:
    setting_row = session.query(Setting).filter(Setting.key == "invoice_prefix").first()
    prefix_base = setting_row.value if setting_row and setting_row.value else "INV-"
    today_str = datetime.now().strftime("%Y%m%d")
    prefix = f"{prefix_base}{today_str}-"
    count_today = session.query(Invoice).filter(Invoice.invoice_number.like(f"{prefix}%")).count()
    return f"{prefix}{count_today + 1:04d}"


def _format_currency(amount: float) -> str:
    return f"{amount:,.0f} تومان"


def _calc_totals(items: list, shipping_cost: float, discount_type: str | None, discount_value: float):
    subtotal = sum(item["line_total"] for item in items)
    total = subtotal + shipping_cost
    if discount_type == DiscountType.amount.value:
        total -= discount_value
    elif discount_type == DiscountType.percent.value:
        total -= subtotal * (discount_value / 100.0)
    total = max(total, 0)
    return subtotal, total


def _get_stock_warnings(items: list) -> list:
    """اگه تعداد سفارش‌شده از موجودی واقعی انبار بیشتر باشه، برای هر آیتم یه خط هشدار برمی‌گردونه"""
    stock_by_name = {p["name"]: p["stock"] for p in get_product_list()}
    warnings = []
    for item in items:
        available = stock_by_name.get(item["product_name"])
        if available is not None and item["quantity"] > available:
            warnings.append(
                f"⚠️ «{item['product_name']}»: سفارش {item['quantity']} عدد ولی موجودی انبار فقط {available} عدده"
            )
    return warnings


def _build_preview_text(context: ContextTypes.DEFAULT_TYPE, customer: Customer) -> str:
    items = context.user_data.get("inv_items", [])
    shipping_cost = context.user_data.get("inv_shipping_cost", 0)
    discount_type = context.user_data.get("inv_discount_type")
    discount_value = context.user_data.get("inv_discount_value", 0)

    subtotal, total = _calc_totals(items, shipping_cost, discount_type, discount_value)

    lines = [
        "🧾 پیش‌نمایش فاکتور",
        "━━━━━━━━━━━━━━",
        f"👤 مشتری: {customer.full_name}",
        f"📞 تلفن/آیدی: {customer.phone}",
        "━━━━━━━━━━━━━━",
        "اقلام:",
    ]
    for idx, item in enumerate(items, start=1):
        lines.append(f"{idx}. {item['product_name']} × {item['quantity']} = {_format_currency(item['line_total'])}")

    lines.append("━━━━━━━━━━━━━━")
    lines.append(f"جمع جزء: {_format_currency(subtotal)}")
    lines.append(f"هزینه ارسال: {_format_currency(shipping_cost)}")

    if discount_type and discount_value:
        label = f"{discount_value}%" if discount_type == DiscountType.percent.value else _format_currency(discount_value)
        lines.append(f"تخفیف: {label}")

    lines.append(f"💰 مبلغ نهایی: {_format_currency(total)}")

    return "\n".join(lines)


def _get_product_keyboard() -> InlineKeyboardMarkup:
    products = get_product_list()
    keyboard = []
    
    if products:
        for p in products:
            btn_text = f"📦 {p['name']} | {_format_currency(p['unit_price'])} (موجودی: {p['stock']})"
            keyboard.append([InlineKeyboardButton(btn_text, callback_data=f"{CB}sel_prod_{p['id']}")])
            
    keyboard.append([InlineKeyboardButton("📝 کالای متفرقه (خارج از لیست)", callback_data=f"{CB}custom_item")])
    return InlineKeyboardMarkup(keyboard)


async def open_invoice_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    keyboard = ReplyKeyboardMarkup([
        [KeyboardButton("👤 ثبت مشتری جدید"), KeyboardButton("🧾 شروع فاکتور جدید")],
        [KeyboardButton("🏠 منوی اصلی")]
    ], resize_keyboard=True)
    text = "بخش فاکتور 🧾\nیک گزینه را انتخاب کنید:"
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.message.delete()
        await context.bot.send_message(update.effective_chat.id, text, reply_markup=keyboard)
    else:
        await update.message.reply_text(text, reply_markup=keyboard)



async def reg_customer_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.callback_query:
        await update.callback_query.answer()
    
    if context.user_data.get("reg_flow") != "invoice":
        context.user_data["reg_flow"] = "standalone"

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("مشتری عزیز (برای مشتری‌های غریبه)", callback_data=f"{CB}unknown_customer")]
    ])
    
    text = "👤 ثبت مشتری جدید\n\nلطفاً نام و نام‌خانوادگی مشتری را وارد کنید:"
    if update.callback_query:
        await update.callback_query.edit_message_text(text, reply_markup=keyboard)
    else:
        await update.message.reply_text(text, reply_markup=keyboard)
    return CUSTOMER_REG_NAME


async def receive_customer_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    name = (update.message.text or "").strip()
    if not name:
        await update.message.reply_text("نام نمی‌تواند خالی باشد. لطفاً دوباره وارد کنید:")
        return CUSTOMER_REG_NAME

    context.user_data["reg_name"] = name
    
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("اضافه کردن هردو", callback_data=f"{CB}add_both_contact")],
        [InlineKeyboardButton("رد کردن", callback_data=f"{CB}skip_contact")]
    ])
    
    await update.message.reply_text("🆔 آیدی تلگرام / شماره تلفن مشتری را وارد کنید:", reply_markup=keyboard)
    return CUSTOMER_REG_PHONE


async def unknown_customer_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    
    context.user_data["reg_name"] = "مشتری عزیز"
    
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("اضافه کردن هردو", callback_data=f"{CB}add_both_contact")],
        [InlineKeyboardButton("رد کردن", callback_data=f"{CB}skip_contact")]
    ])
    
    await query.edit_message_text("🆔 آیدی تلگرام / شماره تلفن مشتری را وارد کنید:", reply_markup=keyboard)
    return CUSTOMER_REG_PHONE


async def receive_customer_contact(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = (update.message.text or "").strip()
    phone = text if re.match(r'^[\d\+\-\s]+$', text) else "ندارد"
    telegram_id = text if phone == "ندارد" else None
        
    return await _finalize_customer_registration(update, context, phone, telegram_id)


async def ask_both_contact(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    await query.edit_message_text("لطفاً شماره تلفن و آیدی تلگرام را با یک فاصله وارد کنید:\n(مثال: 09123456789 username@)")
    return CUSTOMER_REG_TELEGRAM_ID


async def skip_customer_contact(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    return await _finalize_customer_registration(query, context, "ندارد", None)


async def receive_both_contact(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = (update.message.text or "").strip()
    parts = text.split()
    phone = parts[0] if len(parts) > 0 else "ندارد"
    telegram_id = parts[1] if len(parts) > 1 else None
    return await _finalize_customer_registration(update, context, phone, telegram_id)


async def _finalize_customer_registration(update_or_query, context: ContextTypes.DEFAULT_TYPE, phone: str, telegram_id: str | None) -> int:
    session = get_session()
    try:
        customer = Customer(
            full_name=context.user_data.get("reg_name"),
            phone=phone,
            telegram_id=telegram_id,
        )
        session.add(customer)
        session.commit()
        session.refresh(customer)
        customer_id = customer.id
        customer_name = customer.full_name
    finally:
        session.close()

    flow = context.user_data.get("reg_flow")

    if flow == "invoice":
        context.user_data["inv_customer_id"] = customer_id
        context.user_data["inv_items"] = []
        context.user_data.pop("reg_flow", None)
        context.user_data.pop("reg_name", None)

        text = f"✅ مشتری «{customer_name}» با موفقیت ثبت شد.\n\n📦 نام اولین محصول را وارد کنید یا از لیست زیر انتخاب کنید:"
        kb = _get_product_keyboard()
        
        if isinstance(update_or_query, Update):
            await update_or_query.message.reply_text(text, reply_markup=kb)
        else:
            await update_or_query.edit_message_text(text, reply_markup=kb)
        return ITEM_NAME

    context.user_data.pop("reg_flow", None)
    context.user_data.pop("reg_name", None)

    text = f"✅ مشتری «{customer_name}» با موفقیت ثبت شد."
    if isinstance(update_or_query, Update):
        await update_or_query.message.reply_text(text)
    else:
        await update_or_query.edit_message_text(text)
    return ConversationHandler.END


async def start_invoice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.callback_query:
        await update.callback_query.answer()

    _reset_invoice_data(context)
    context.user_data["inv_items"] = []

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ ثبت مشتری جدید", callback_data=f"{CB}reg_customer_start")]
    ])
    text = "🔍 نام یا شماره تلفن مشتری را برای جستجو وارد کنید:\n(در صورت مشتری جدید، از دکمه زیر استفاده کنید)"
    if update.callback_query:
        await update.callback_query.edit_message_text(text, reply_markup=keyboard)
    else:
        await update.message.reply_text(text, reply_markup=keyboard)
    context.user_data["reg_flow"] = "invoice"
    return CUSTOMER_SEARCH


async def receive_customer_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query_text = (update.message.text or "").strip()
    if not query_text:
        await update.message.reply_text("لطفاً یک متن برای جستجو وارد کنید:")
        return CUSTOMER_SEARCH

    session = get_session()
    try:
        results = session.query(Customer).filter(
            or_(Customer.full_name.contains(query_text), Customer.phone.contains(query_text))
        ).limit(10).all()
        buttons = [[InlineKeyboardButton(f"{c.full_name} - {c.phone}", callback_data=f"{CB}select_customer_{c.id}")] for c in results]
    finally:
        session.close()

    buttons.append([InlineKeyboardButton("➕ ثبت مشتری جدید", callback_data=f"{CB}reg_customer_start")])

    if not results:
        await update.message.reply_text(
            "❌ مشتری‌ای با این مشخصات پیدا نشد.\nمی‌توانید دوباره جستجو کنید یا مشتری جدید ثبت کنید:",
            reply_markup=InlineKeyboardMarkup(buttons),
        )
        return CUSTOMER_SEARCH

    await update.message.reply_text("یکی از مشتریان زیر را انتخاب کنید:", reply_markup=InlineKeyboardMarkup(buttons))
    return CUSTOMER_SELECT


async def select_customer(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()

    customer_id = int(query.data.replace(f"{CB}select_customer_", ""))
    context.user_data["inv_customer_id"] = customer_id
    context.user_data.pop("reg_flow", None)

    kb = _get_product_keyboard()
    text = "✅ مشتری انتخاب شد.\n\n📦 نام محصول اول را وارد کنید یا از لیست زیر انتخاب کنید:"
    await query.edit_message_text(text, reply_markup=kb)
    return ITEM_NAME


async def select_product_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    prod_id = int(query.data.replace(f"{CB}sel_prod_", ""))
    
    products = get_product_list()
    prod = next((p for p in products if p['id'] == prod_id), None)
    
    if prod:
        context.user_data["inv_current_item"] = {
            "product_name": prod['name'],
            "product_id": prod['id'],
            "default_price": prod['unit_price']
        }
        await query.edit_message_text(f"✅ محصول «{prod['name']}» انتخاب شد.\n\n🔢 تعداد این محصول را وارد کنید:")
    else:
        await query.edit_message_text("❌ محصول یافت نشد. لطفاً نام محصول را دستی وارد کنید:")
        return ITEM_NAME
        
    return ITEM_QTY


async def custom_item_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["inv_current_item"] = {"product_name": "کالای متفرقه"}
    await query.edit_message_text("🔢 تعداد این محصول (کالای متفرقه) را وارد کنید:")
    return ITEM_QTY


async def receive_item_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    name = (update.message.text or "").strip()
    if not name:
        await update.message.reply_text("نام محصول نمی‌تواند خالی باشد. دوباره وارد کنید:")
        return ITEM_NAME

    context.user_data["inv_current_item"] = {"product_name": name}
    await update.message.reply_text("🔢 تعداد این محصول را وارد کنید:")
    return ITEM_QTY


async def receive_item_qty(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = (update.message.text or "").strip()
    if not text.isdigit() or int(text) <= 0:
        await update.message.reply_text("تعداد باید یک عدد صحیح مثبت باشد. دوباره وارد کنید:")
        return ITEM_QTY

    context.user_data["inv_current_item"]["quantity"] = int(text)
    
    current_item = context.user_data["inv_current_item"]
    default_price = current_item.get("default_price")
    
    if default_price is not None:
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton(f"✅ تایید قیمت سیستم ({_format_currency(default_price)})", callback_data=f"{CB}conf_price_{default_price}")]
        ])
        await update.message.reply_text(
            "💵 قیمت واحد این محصول را به تومان تایپ کنید:\n"
            "(یا برای اعمال قیمت پیش‌فرض سیستم، دکمه زیر را بزنید)", 
            reply_markup=kb
        )
    else:
        await update.message.reply_text("💵 قیمت واحد این محصول را به تومان وارد کنید:")
        
    return ITEM_PRICE


async def confirm_price_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    price = float(query.data.replace(f"{CB}conf_price_", ""))
    return await _process_item_price(update, context, price, is_query=True)


async def receive_item_price(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = (update.message.text or "").strip().replace(",", "")
    try:
        price = float(text)
        if price < 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("قیمت نامعتبر است. لطفاً یک عدد وارد کنید:")
        return ITEM_PRICE

    return await _process_item_price(update, context, price, is_query=False)


async def _process_item_price(update: Update, context: ContextTypes.DEFAULT_TYPE, price: float, is_query: bool) -> int:
    current_item = context.user_data["inv_current_item"]
    current_item["unit_price"] = price
    current_item["line_total"] = price * current_item["quantity"]

    context.user_data.setdefault("inv_items", []).append(current_item)
    context.user_data.pop("inv_current_item", None)

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ افزودن محصول دیگر", callback_data=f"{CB}add_more_item")],
        [InlineKeyboardButton("➡️ ادامه (پایان اقلام)", callback_data=f"{CB}finish_items")],
    ])
    
    text = f"✅ «{current_item['product_name']}» به فاکتور اضافه شد.\nآیا محصول دیگری هم دارید؟"
    if is_query:
        await update.callback_query.edit_message_text(text, reply_markup=keyboard)
    else:
        await update.message.reply_text(text, reply_markup=keyboard)
        
    return ITEM_MORE


async def handle_item_more(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()

    if query.data == f"{CB}add_more_item":
        kb = _get_product_keyboard()
        text = "📦 نام محصول بعدی را وارد کنید یا از لیست زیر انتخاب کنید:"
        await query.edit_message_text(text, reply_markup=kb)
        return ITEM_NAME

    await query.edit_message_text("🚚 هزینه ارسال را به تومان وارد کنید (در صورت نبود، عدد 0 را وارد کنید):")
    return SHIPPING_COST


async def receive_shipping_cost(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = (update.message.text or "").strip().replace(",", "")
    try:
        shipping_cost = float(text)
        if shipping_cost < 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("مقدار نامعتبر است. لطفاً یک عدد (یا 0) وارد کنید:")
        return SHIPPING_COST

    context.user_data["inv_shipping_cost"] = shipping_cost

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("بدون تخفیف", callback_data=f"{CB}discount_none")],
        [InlineKeyboardButton("مبلغ ثابت", callback_data=f"{CB}discount_amount")],
        [InlineKeyboardButton("درصدی", callback_data=f"{CB}discount_percent")],
    ])
    await update.message.reply_text("🏷 نوع تخفیف را انتخاب کنید:", reply_markup=keyboard)
    return DISCOUNT_TYPE


async def handle_discount_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()

    if query.data == f"{CB}discount_none":
        context.user_data["inv_discount_type"] = None
        context.user_data["inv_discount_value"] = 0
        return await _show_preview(query, context)

    if query.data == f"{CB}discount_amount":
        context.user_data["inv_discount_type"] = DiscountType.amount.value
        await query.edit_message_text("💵 مبلغ تخفیف را به تومان وارد کنید:")
    else:
        context.user_data["inv_discount_type"] = DiscountType.percent.value
        await query.edit_message_text("📊 درصد تخفیف را وارد کنید (عدد بین 0 تا 100):")

    return DISCOUNT_VALUE


async def receive_discount_value(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = (update.message.text or "").strip().replace(",", "")
    try:
        value = float(text)
        if value < 0:
            raise ValueError
        if context.user_data.get("inv_discount_type") == DiscountType.percent.value and value > 100:
            raise ValueError
    except ValueError:
        await update.message.reply_text("مقدار نامعتبر است. دوباره وارد کنید:")
        return DISCOUNT_VALUE

    context.user_data["inv_discount_value"] = value
    return await _show_preview(update, context)


async def _show_preview(update_or_query, context: ContextTypes.DEFAULT_TYPE) -> int:
    session = get_session()
    try:
        customer = session.query(Customer).get(context.user_data.get("inv_customer_id"))
    finally:
        session.close()

    if customer is None:
        text = "❌ مشتری یافت نشد. عملیات لغو شد."
        if isinstance(update_or_query, Update):
            await update_or_query.message.reply_text(text)
        else:
            await update_or_query.edit_message_text(text)
        _reset_invoice_data(context)
        return ConversationHandler.END

    items = context.user_data.get("inv_items", [])
    stock_warnings = _get_stock_warnings(items)
    if stock_warnings:
        text = "❌ ثبت این فاکتور امکان‌پذیر نیست، چون موجودی انبار کافی نیست:\n"
        text += "\n".join(stock_warnings)
        text += "\n\nلطفاً اقلام را با تعداد درست دوباره وارد کنید."
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔁 اصلاح اقلام", callback_data=f"{CB}retry_items")],
            [InlineKeyboardButton("❌ انصراف", callback_data=f"{CB}cancel")],
        ])
        if isinstance(update_or_query, Update):
            await update_or_query.message.reply_text(text, reply_markup=keyboard)
        else:
            await update_or_query.edit_message_text(text, reply_markup=keyboard)
        return PREVIEW_CONFIRM

    preview_text = _build_preview_text(context, customer)

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ تایید و ثبت", callback_data=f"{CB}confirm")],
        [InlineKeyboardButton("❌ انصراف", callback_data=f"{CB}cancel")],
    ])

    if isinstance(update_or_query, Update):
        await update_or_query.message.reply_text(preview_text, reply_markup=keyboard)
    else:
        await update_or_query.edit_message_text(preview_text, reply_markup=keyboard)

    return PREVIEW_CONFIRM


async def retry_items(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["inv_items"] = []
    kb = _get_product_keyboard()
    text = "🔁 اقلام قبلی پاک شد. لطفاً اقلام فاکتور را با تعداد درست دوباره اضافه کنید:"
    await query.edit_message_text(text, reply_markup=kb)
    return ITEM_NAME


async def handle_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()

    items = context.user_data.get("inv_items", [])
    shipping_cost = context.user_data.get("inv_shipping_cost", 0)
    discount_type = context.user_data.get("inv_discount_type")
    discount_value = context.user_data.get("inv_discount_value", 0)
    customer_id = context.user_data.get("inv_customer_id")

    if not items or not customer_id:
        await query.edit_message_text("❌ اطلاعات فاکتور ناقص است. عملیات لغو شد.")
        _reset_invoice_data(context)
        return ConversationHandler.END

    # چک نهایی موجودی، درست قبل از ثبت — برای وقتی بین نمایش پیش‌نمایش و زدن تایید،
    # موجودی از یه‌جای دیگه (مثلاً پنل وب یا یه فاکتور دیگه) مصرف شده باشه
    stock_warnings = _get_stock_warnings(items)
    if stock_warnings:
        text = "❌ موجودی انبار در این فاصله تغییر کرده و دیگر کافی نیست:\n"
        text += "\n".join(stock_warnings)
        text += "\n\nفاکتور ثبت نشد. لطفاً اقلام را دوباره وارد کنید."
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔁 اصلاح اقلام", callback_data=f"{CB}retry_items")],
            [InlineKeyboardButton("❌ انصراف", callback_data=f"{CB}cancel")],
        ])
        await query.edit_message_text(text, reply_markup=keyboard)
        return PREVIEW_CONFIRM

    subtotal, total = _calc_totals(items, shipping_cost, discount_type, discount_value)

    invoice_id = None
    invoice_number = ""
    
    session = get_session()
    try:
        customer = session.query(Customer).get(customer_id)
        with invoice_number_lock:
            invoice = Invoice(
                invoice_number=_generate_invoice_number(session),
                customer_id=customer_id,
                shipping_cost=shipping_cost,
                discount_type=DiscountType(discount_type) if discount_type else None,
                discount_value=discount_value,
                subtotal=subtotal,
                total_amount=total,
                status=InvoiceStatus.final,
                payment_status=PaymentStatus.unpaid,
            )
            session.add(invoice)
            session.flush()

            for item in items:
                session.add(InvoiceItem(
                    invoice_id=invoice.id,
                    product_id=item.get("product_id"),
                    product_name=item["product_name"],
                    quantity=item["quantity"],
                    unit_price=item["unit_price"],
                    line_total=item["line_total"],
                ))

            session.commit()
            session.refresh(invoice)

        invoice_id = invoice.id
        invoice_number = invoice.invoice_number
    finally:
        session.close()

    if invoice_id:
        await deduct_stock(invoice_id, context)

    await query.edit_message_text(f"✅ فاکتور «{invoice_number}» با موفقیت ثبت شد.\n⏳ در حال ساخت PDF...")

    try:
        pdf_path = await generate_invoice_pdf(invoice_id, context.bot)
        if pdf_path and os.path.exists(pdf_path):
            with open(pdf_path, "rb") as pdf_f:
                await query.message.reply_document(
                    document=pdf_f,
                    filename=f"{invoice_number}.pdf",
                    caption=f"🧾 فاکتور {invoice_number}",
                )
        else:
            await query.message.reply_text("⚠️ فاکتور ثبت شد ولی ساخت فایل PDF ناموفق بود.")
    except Exception as e:
        await query.message.reply_text(f"⚠️ فاکتور ثبت شد ولی خطایی در ساخت PDF رخ داد:\n{e}")

    _reset_invoice_data(context)
    return ConversationHandler.END


async def handle_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    await query.edit_message_text("❌ عملیات ثبت فاکتور لغو شد.")
    _reset_invoice_data(context)
    return ConversationHandler.END


async def cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text("❌ عملیات لغو شد.")
    _reset_invoice_data(context)
    return ConversationHandler.END


def register_invoice_handlers(application: Application) -> None:
    conv_handler = ConversationHandler(
        entry_points=[
            MessageHandler(filters.Regex('^👤 ثبت مشتری جدید$'), reg_customer_start),
            CallbackQueryHandler(reg_customer_start, pattern=f"^{CB}reg_customer_start$"),
            MessageHandler(filters.Regex('^🧾 شروع فاکتور جدید$'), start_invoice),
            CallbackQueryHandler(start_invoice, pattern=f"^{CB}start_invoice$"),
        ],
        states={
            CUSTOMER_SEARCH: [
                MessageHandler((filters.TEXT & ~filters.COMMAND & ~filters.Regex('^🏠 منوی اصلی$')), receive_customer_search),
                MessageHandler(filters.Regex('^👤 ثبت مشتری جدید$'), reg_customer_start),
            CallbackQueryHandler(reg_customer_start, pattern=f"^{CB}reg_customer_start$"),
            ],
            CUSTOMER_REG_NAME: [
                MessageHandler((filters.TEXT & ~filters.COMMAND & ~filters.Regex('^🏠 منوی اصلی$')), receive_customer_name),
                CallbackQueryHandler(unknown_customer_callback, pattern=f"^{CB}unknown_customer$"),
            ],
            CUSTOMER_REG_PHONE: [
                CallbackQueryHandler(ask_both_contact, pattern=f"^{CB}add_both_contact$"),
                CallbackQueryHandler(skip_customer_contact, pattern=f"^{CB}skip_contact$"),
                MessageHandler((filters.TEXT & ~filters.COMMAND & ~filters.Regex('^🏠 منوی اصلی$')), receive_customer_contact),
            ],
            CUSTOMER_REG_TELEGRAM_ID: [
                MessageHandler((filters.TEXT & ~filters.COMMAND & ~filters.Regex('^🏠 منوی اصلی$')), receive_both_contact),
            ],
            CUSTOMER_SELECT: [
                CallbackQueryHandler(select_customer, pattern=f"^{CB}select_customer_"),
                MessageHandler(filters.Regex('^👤 ثبت مشتری جدید$'), reg_customer_start),
            CallbackQueryHandler(reg_customer_start, pattern=f"^{CB}reg_customer_start$"),
            ],
            ITEM_NAME: [
                MessageHandler((filters.TEXT & ~filters.COMMAND & ~filters.Regex('^🏠 منوی اصلی$')), receive_item_name),
                CallbackQueryHandler(custom_item_callback, pattern=f"^{CB}custom_item$"),
                CallbackQueryHandler(select_product_callback, pattern=f"^{CB}sel_prod_")
            ],
            ITEM_QTY: [MessageHandler((filters.TEXT & ~filters.COMMAND & ~filters.Regex('^🏠 منوی اصلی$')), receive_item_qty)],
            ITEM_PRICE: [
                MessageHandler((filters.TEXT & ~filters.COMMAND & ~filters.Regex('^🏠 منوی اصلی$')), receive_item_price),
                CallbackQueryHandler(confirm_price_callback, pattern=f"^{CB}conf_price_")
            ],
            ITEM_MORE: [
                CallbackQueryHandler(handle_item_more, pattern=f"^{CB}add_more_item$"),
                CallbackQueryHandler(handle_item_more, pattern=f"^{CB}finish_items$"),
            ],
            SHIPPING_COST: [MessageHandler((filters.TEXT & ~filters.COMMAND & ~filters.Regex('^🏠 منوی اصلی$')), receive_shipping_cost)],
            DISCOUNT_TYPE: [
                CallbackQueryHandler(handle_discount_type, pattern=f"^{CB}discount_none$"),
                CallbackQueryHandler(handle_discount_type, pattern=f"^{CB}discount_amount$"),
                CallbackQueryHandler(handle_discount_type, pattern=f"^{CB}discount_percent$"),
            ],
            DISCOUNT_VALUE: [MessageHandler((filters.TEXT & ~filters.COMMAND & ~filters.Regex('^🏠 منوی اصلی$')), receive_discount_value)],
            PREVIEW_CONFIRM: [
                CallbackQueryHandler(handle_confirm, pattern=f"^{CB}confirm$"),
                CallbackQueryHandler(handle_cancel, pattern=f"^{CB}cancel$"),
                CallbackQueryHandler(retry_items, pattern=f"^{CB}retry_items$"),
            ],
        },
        fallbacks=[
            CommandHandler("cancel", cancel_command),
            MessageHandler(filters.Regex("^🏠 منوی اصلی$"), home_button_handler)
        ],
        name="invoice_new_conversation",
        persistent=False,
    )

    application.add_handler(CallbackQueryHandler(open_invoice_menu, pattern=f"^{CB}open_menu$"))
    application.add_handler(MessageHandler(filters.Regex("^🧾 فاکتور$"), open_invoice_menu))
    application.add_handler(conv_handler)


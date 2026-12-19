
import os
import zipfile
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters
)

import config
from database.db import get_session
from database.models import Setting
from handlers.core_handlers import home_button_handler
import tempfile
from ai_context_packer import pack_codebase

# بازه State های فاز 6
SET_SHOP_NAME = 601
SET_SHOP_PHONE = 602
SET_INVOICE_PREFIX = 603
SET_INVOICE_COUNTER = 604
SET_SHOP_LOGO = 605  # State جدید برای لوگو

async def settings_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not config.is_admin(user_id):
        msg = "⛔️ شما دسترسی به بخش تنظیمات را ندارید."
        if update.callback_query:
            await update.callback_query.answer(msg, show_alert=True)
        else:
            await update.message.reply_text(msg)
        return ConversationHandler.END

    session = get_session()
    try:
        shop_name = session.query(Setting).filter_by(key="shop_name").first()
        shop_phone = session.query(Setting).filter_by(key="shop_phone").first()
        inv_prefix = session.query(Setting).filter_by(key="invoice_prefix").first()
        shop_logo = session.query(Setting).filter_by(key="shop_logo").first()
        
        name_val = shop_name.value if shop_name else "تنظیم نشده"
        phone_val = shop_phone.value if shop_phone else "تنظیم نشده"
        prefix_val = inv_prefix.value if inv_prefix else "INV-"
        logo_status = "ثبت شده ✅" if shop_logo else "تنظیم نشده"
    finally:
        session.close()

    text = "⚙️ **تنظیمات سیستم**\nلطفاً یک گزینه را انتخاب کنید:"
    keyboard = [
        [KeyboardButton("✏️ تغییر نام فروشگاه"), KeyboardButton("✏️ تغییر شماره تماس")],
        [KeyboardButton("🖼 تغییر لوگو"), KeyboardButton("✏️ تغییر پیشوند فاکتور")],
    ]
    # دکمه‌ی بک‌آپ فوری فقط برای owner دیده می‌شه، نه بقیه‌ی ادمین‌ها/مشتری‌ها
    if config.is_owner(user_id):
        keyboard.append([KeyboardButton("💾 بک‌آپ فوری دیتابیس")])
        keyboard.append([KeyboardButton("📦 دانلود پروژه")])
    keyboard.append([KeyboardButton("🏠 منوی اصلی")])
    reply_markup = ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.message.delete()
        await context.bot.send_message(update.effective_chat.id, text, reply_markup=reply_markup, parse_mode='Markdown')
    else:
        await update.message.reply_text(text, reply_markup=reply_markup, parse_mode='Markdown')
    return ConversationHandler.END


    session = get_session()
    try:
        shop_name = session.query(Setting).filter_by(key="shop_name").first()
        shop_phone = session.query(Setting).filter_by(key="shop_phone").first()
        inv_prefix = session.query(Setting).filter_by(key="invoice_prefix").first()
        shop_logo = session.query(Setting).filter_by(key="shop_logo").first()
        
        name_val = shop_name.value if shop_name else "تنظیم نشده"
        phone_val = shop_phone.value if shop_phone else "تنظیم نشده"
        prefix_val = inv_prefix.value if inv_prefix else "INV-"
        logo_status = "ثبت شده ✅" if shop_logo else "تنظیم نشده"
    finally:
        session.close()

    text = (
        "⚙️ **تنظیمات سیستم**\n"
        "━━━━━━━━━━━━━━\n"
        f"🏷 نام فروشگاه: `{name_val}`\n"
        f"📞 شماره تماس: `{phone_val}`\n"
        f"🔢 پیشوند فاکتور: `{prefix_val}`\n"
        f"🖼 وضعیت لوگو: `{logo_status}`\n"
        "━━━━━━━━━━━━━━\n"
        "لطفاً یک گزینه را انتخاب کنید:"
    )

    # URL پنل وب (از config.py - باید HTTPS باشد)
    webapp_url = config.WEBAPP_URL

    keyboard = [
        [InlineKeyboardButton("📊 داشبورد گرافیکی (پنل وب)", web_app=WebAppInfo(url=webapp_url))],
        [InlineKeyboardButton("✏️ تغییر نام فروشگاه", callback_data="settings_edit_name"),
         InlineKeyboardButton("✏️ تغییر شماره تماس", callback_data="settings_edit_phone")],
        [InlineKeyboardButton("🖼 تغییر لوگو", callback_data="settings_edit_logo"),
         InlineKeyboardButton("✏️ تغییر پیشوند فاکتور", callback_data="settings_edit_prefix")],
        [InlineKeyboardButton("💾 بک‌آپ فوری دیتابیس", callback_data="settings_backup_now")],
        [InlineKeyboardButton("🏠 منوی اصلی", callback_data="main_menu")],
    ]
    
    reply_markup = InlineKeyboardMarkup(keyboard)

    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.edit_message_text(text, reply_markup=reply_markup, parse_mode='Markdown')
    else:
        await update.message.reply_text(text, reply_markup=reply_markup, parse_mode='Markdown')
    
    return ConversationHandler.END


# --- توابع ویرایش تنظیمات ---
async def ask_shop_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [[InlineKeyboardButton("انصراف", callback_data="settings_menu")]]
    text = "🏷 لطفاً نام جدید فروشگاه را وارد کنید:"
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
    else:
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
    return SET_SHOP_NAME

async def save_shop_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    return await _save_setting(update, "shop_name", update.message.text.strip(), "نام فروشگاه")


async def ask_shop_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [[InlineKeyboardButton("انصراف", callback_data="settings_menu")]]
    text = "📞 لطفاً شماره تماس فروشگاه را وارد کنید:"
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
    else:
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
    return SET_SHOP_PHONE

async def save_shop_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    return await _save_setting(update, "shop_phone", update.message.text.strip(), "شماره تماس")


async def ask_invoice_prefix(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [[InlineKeyboardButton("انصراف", callback_data="settings_menu")]]
    text = "🔢 پیشوند شماره‌گذاری فاکتورها را وارد کنید (مثال: INV-):"
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
    else:
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
    return SET_INVOICE_PREFIX

async def save_invoice_prefix(update: Update, context: ContextTypes.DEFAULT_TYPE):
    return await _save_setting(update, "invoice_prefix", update.message.text.strip(), "پیشوند فاکتور")


# --- توابع مدیریت لوگو ---
async def ask_shop_logo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [[InlineKeyboardButton("انصراف", callback_data="settings_menu")]]
    text = "🖼 لطفاً تصویر لوگوی فروشگاه را ارسال کنید (به صورت عکس، نه فایل):"
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
    else:
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
    return SET_SHOP_LOGO

async def save_shop_logo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # گرفتن file_id با کیفیت‌ترین نسخه عکس ارسال شده
    photo_file_id = update.message.photo[-1].file_id
    return await _save_setting(update, "shop_logo", photo_file_id, "لوگوی فروشگاه")


async def _save_setting(update: Update, key: str, value: str, label: str):
    session = get_session()
    try:
        setting = session.query(Setting).filter_by(key=key).first()
        if not setting:
            setting = Setting(key=key, value=value)
            session.add(setting)
        else:
            setting.value = value
        session.commit()
    finally:
        session.close()

    keyboard = [[InlineKeyboardButton("🔙 بازگشت به تنظیمات", callback_data="settings_menu")]]
    await update.message.reply_text(f"✅ {label} با موفقیت ذخیره شد.", reply_markup=InlineKeyboardMarkup(keyboard))
    return ConversationHandler.END


# --- توابع بک‌آپ ---
async def send_database_backup(context: ContextTypes.DEFAULT_TYPE, chat_id: int):
    """ساخت فایل زیپ از دیتابیس و ارسال آن"""
    db_path = config.DB_PATH
    if not os.path.exists(db_path):
        await context.bot.send_message(chat_id, "❌ فایل دیتابیس یافت نشد.")
        return

    backup_dir = config.BACKUP_DIR
    os.makedirs(backup_dir, exist_ok=True)
    
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_path = os.path.join(backup_dir, f"db_backup_{timestamp}.zip")

    try:
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
            zipf.write(db_path, os.path.basename(db_path))

        with open(zip_path, 'rb') as f:
            await context.bot.send_document(
                chat_id=chat_id,
                document=f,
                caption=f"💾 بک‌آپ دیتابیس\n📅 تاریخ: {datetime.now().strftime('%Y-%m-%d %H:%M')}"
            )
    except Exception as e:
        await context.bot.send_message(chat_id, f"❌ خطا در تولید بک‌آپ:\n{str(e)}")

async def send_backup_to_owners(context: ContextTypes.DEFAULT_TYPE):
    """بک‌آپ رو فقط برای اونرها می‌فرسته، برای ادمین‌های عادی هیچی نمی‌فرسته"""
    for owner_id in config.OWNER_IDS:
        await send_database_backup(context, owner_id)

async def manual_backup_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not config.is_owner(update.effective_user.id):
        await query.answer("⛔️ این گزینه فقط برای اونر است.", show_alert=True)
        return
    await query.answer("در حال تهیه بک‌آپ...")
    await send_backup_to_owners(context)

async def manual_backup_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not config.is_owner(update.effective_user.id):
        return
    await update.message.reply_text("⏳ در حال تهیه بک‌آپ...")
    await send_backup_to_owners(context)

async def weekly_backup_job(context: ContextTypes.DEFAULT_TYPE):
    """جاب زمان‌بندی شده برای بک‌آپ هفتگی"""
    await send_backup_to_owners(context)


# --- دانلود پروژه (فقط اونر) ---
DOWNLOAD_LIMIT_BYTES = 49 * 1024 * 1024

FULL_ZIP_IGNORE_DIRS = {
    '.git', '__pycache__', 'venv', '.venv', 'env',
    'node_modules', '.idea', '.vscode', '.mypy_cache',
    '.pytest_cache', '.cache', '.tox',
}

def build_full_project_zip() -> str:
    base_dir = config.BASE_DIR
    fd, zip_path = tempfile.mkstemp(suffix=".zip", prefix="full_project_")
    os.close(fd)
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
        for root, dirs, files in os.walk(base_dir):
            dirs[:] = [d for d in dirs if d not in FULL_ZIP_IGNORE_DIRS]
            for f in files:
                full_path = os.path.join(root, f)
                zipf.write(full_path, os.path.relpath(full_path, base_dir))
    return zip_path


async def ask_download_project_type(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not config.is_owner(user_id):
        msg = "⛔️ این گزینه فقط برای اونر است."
        if update.callback_query:
            await update.callback_query.answer(msg, show_alert=True)
        else:
            await update.message.reply_text(msg)
        return
    keyboard = [
        [InlineKeyboardButton("📁 کل فایل‌های پروژه (ZIP کامل)", callback_data="download_project_full")],
        [InlineKeyboardButton("📄 فقط خلاصه‌ی متنی (AI Context)", callback_data="download_project_text")],
        [InlineKeyboardButton("🔙 بازگشت", callback_data="settings_menu")],
    ]
    text = (
        "📦 **دانلود پروژه**\n"
        "کل فایل‌های پروژه (همراه دیتابیس و `.env`) رو می‌خوای، یا فقط خلاصه‌ی متنیِ کد؟"
    )
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')
    else:
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')


async def download_project_full_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not config.is_owner(update.effective_user.id):
        await query.answer("⛔️ این گزینه فقط برای اونر است.", show_alert=True)
        return
    await query.answer("در حال زیپ کردن کل پروژه...")
    zip_path = None
    try:
        zip_path = build_full_project_zip()
        size = os.path.getsize(zip_path)
        if size > DOWNLOAD_LIMIT_BYTES:
            await context.bot.send_message(
                update.effective_chat.id,
                f"❌ حجم زیپ حدود {size // (1024*1024)} مگابایته و از سقف ۵۰ مگابایتی تلگرام رد می‌شه.\n"
                "پوشه‌ی backups/ رو خالی کن و دوباره امتحان کن، یا از «خلاصه‌ی متنی» استفاده کن."
            )
            return
        with open(zip_path, 'rb') as f:
            await context.bot.send_document(
                chat_id=update.effective_chat.id,
                document=f,
                filename=f"project_full_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip",
                caption="📦 کل فایل‌های پروژه — فقط برای اونر."
            )
    except Exception as e:
        await context.bot.send_message(update.effective_chat.id, f"❌ خطا:\n{str(e)}")
    finally:
        if zip_path and os.path.exists(zip_path):
            os.remove(zip_path)


async def download_project_text_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not config.is_owner(update.effective_user.id):
        await query.answer("⛔️ این گزینه فقط برای اونر است.", show_alert=True)
        return
    await query.answer("در حال ساخت خلاصه‌ی متنی...")
    output_path = os.path.join(config.BASE_DIR, "ai_context_dump.txt")
    cwd_before = os.getcwd()
    try:
        os.chdir(config.BASE_DIR)
        pack_codebase(output_filename=output_path)
    except Exception as e:
        await context.bot.send_message(update.effective_chat.id, f"❌ خطا در ساخت خلاصه:\n{str(e)}")
        return
    finally:
        os.chdir(cwd_before)
    try:
        with open(output_path, 'rb') as f:
            await context.bot.send_document(
                chat_id=update.effective_chat.id,
                document=f,
                filename="ai_context_dump.txt",
                caption="📄 خلاصه‌ی متنی پروژه."
            )
    except Exception as e:
        await context.bot.send_message(update.effective_chat.id, f"❌ خطا در ارسال:\n{str(e)}")


# --- ثبت هندلرها ---
def register_settings_handlers(application: Application):
    """ثبت منوها و Conversation های بخش تنظیمات"""
    # کامند پشتیبان /backup
    application.add_handler(CommandHandler("backup", manual_backup_command))
    application.add_handler(MessageHandler(filters.Regex("^💾 بک‌آپ فوری دیتابیس$"), manual_backup_command))
    application.add_handler(CallbackQueryHandler(manual_backup_callback, pattern="^settings_backup_now$"))
    application.add_handler(MessageHandler(filters.Regex("^📦 دانلود پروژه$"), ask_download_project_type))
    application.add_handler(CallbackQueryHandler(ask_download_project_type, pattern="^settings_download_project$"))
    application.add_handler(CallbackQueryHandler(download_project_full_callback, pattern="^download_project_full$"))
    application.add_handler(CallbackQueryHandler(download_project_text_callback, pattern="^download_project_text$"))

    # هندلر Conversation برای دریافت مقادیر متنی و عکس
    conv_handler = ConversationHandler(
        entry_points=[
            MessageHandler(filters.Regex("^⚙️ تنظیمات$"), settings_main_menu),
            CallbackQueryHandler(settings_main_menu, pattern="^settings_menu$"),
            CommandHandler("settings", settings_main_menu),
            MessageHandler(filters.Regex("^✏️ تغییر نام فروشگاه$"), ask_shop_name),
            CallbackQueryHandler(ask_shop_name, pattern="^settings_edit_name$"),
            MessageHandler(filters.Regex("^✏️ تغییر شماره تماس$"), ask_shop_phone),
            CallbackQueryHandler(ask_shop_phone, pattern="^settings_edit_phone$"),
            MessageHandler(filters.Regex("^✏️ تغییر پیشوند فاکتور$"), ask_invoice_prefix),
            CallbackQueryHandler(ask_invoice_prefix, pattern="^settings_edit_prefix$"),
            MessageHandler(filters.Regex("^🖼 تغییر لوگو$"), ask_shop_logo),
            CallbackQueryHandler(ask_shop_logo, pattern="^settings_edit_logo$"),
        ],
        states={
            SET_SHOP_NAME: [MessageHandler((filters.TEXT & ~filters.COMMAND & ~filters.Regex('^🏠 منوی اصلی$')), save_shop_name)],
            SET_SHOP_PHONE: [MessageHandler((filters.TEXT & ~filters.COMMAND & ~filters.Regex('^🏠 منوی اصلی$')), save_shop_phone)],
            SET_INVOICE_PREFIX: [MessageHandler((filters.TEXT & ~filters.COMMAND & ~filters.Regex('^🏠 منوی اصلی$')), save_invoice_prefix)],
            SET_SHOP_LOGO: [MessageHandler(filters.PHOTO, save_shop_logo)],
        },
        fallbacks=[
            MessageHandler(filters.Regex("^⚙️ تنظیمات$"), settings_main_menu),
            CallbackQueryHandler(settings_main_menu, pattern="^settings_menu$"),
            MessageHandler(filters.Regex("^🏠 منوی اصلی$"), home_button_handler)
        ],
        map_to_parent={ConversationHandler.END: ConversationHandler.END}
    )
    application.add_handler(conv_handler)





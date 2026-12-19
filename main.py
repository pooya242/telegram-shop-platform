import asyncio
"""
نقطه‌ی ورود اصلی ربات تلگرام یکپارچه (اجباری - این فایل فقط باید register_* هر
بخش را صدا بزند).

این پروژه حاصل ادغام دو ربات جداگانه در یک فضای مشترک (یک توکن، یک Application) است:
  ۱. ربات فروشگاه/فاکتور/CRM (اصلی، پایه‌ی این ساختار) → از handlers/*
  ۲. ربات پست‌گذار اینستاگرام (پروژه‌ی دوم) → از instagram/instagram_handlers.py

هر دو ربات حالا با /start مشترک در دسترسن:
  - /start یا /menu → منوی اصلی فروشگاه (دکمه‌ی «📸 ربات اینستاگرام» هم توش هست)
  - /instagram یا دکمه‌ی بالا → منوی ربات اینستاگرام
هندلرهای ماژول اینستاگرام در گروه جداگانه‌ای (group=10) ثبت می‌شن تا با
ConversationHandler های فروشگاه (group=0) تداخل نکنن.
"""

import html
import logging
import threading
import traceback

from telegram import Update, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import Application, ContextTypes, TypeHandler, ApplicationHandlerStop

from handlers.support_handler import SUPPORT_BUTTON_TEXT

import config
from database.db import init_db

# هسته مرکزی: منوی اصلی که تمام بخش‌ها را به هم متصل می‌کند
from handlers.core_handlers import register_core_handlers

# هندلرهای بخش فروشگاه/فاکتور/CRM
from handlers.invoice_handlers import register_invoice_handlers
from handlers.invoice_management import register_invoice_management_handlers
from handlers.reports_handlers import register_reports_handlers

# هندلرهای ماژول اینستاگرام (پروژه‌ی دوم، ادغام‌شده)
from instagram.instagram_handlers import register_instagram_handlers

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

RESTRICTED_MESSAGE = (
    "🚫 اکانت شما دسترسی به این ربات را ندارد.\n"
    "در صورتی که خرید کرده‌اید، لطفاً با پشتیبانی تماس بگیرید:\n\n"
    "📞 @support_handle\n"
    "📞 @support_handle"
)


def _restricted_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([[KeyboardButton(SUPPORT_BUTTON_TEXT)]], resize_keyboard=True)


async def restrict_to_admins(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user or config.is_admin(user.id):
        return

    text = update.effective_message.text if update.effective_message and update.effective_message.text else None
    if text == SUPPORT_BUTTON_TEXT or context.user_data.get("in_support_chat"):
        return

    if update.effective_message:
        await update.effective_message.reply_text(RESTRICTED_MESSAGE, reply_markup=_restricted_keyboard())
    raise ApplicationHandlerStop


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    هندلر سراسری خطا (رفع باگ کرش خاموش) — مشترک بین هر دو بخش.
    """
    logger.error("خطای مدیریت‌نشده در پردازش یک آپدیت:", exc_info=context.error)

    tb_string = "".join(
        traceback.format_exception(None, context.error, context.error.__traceback__)
    )
    logger.error("جزئیات کامل خطا:\n%s", tb_string)

    if isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text(
                "⚠️ متأسفانه در پردازش درخواست شما خطایی رخ داد.\n"
                "لطفاً دوباره تلاش کنید یا با دکمه 🏠 خانه به منوی اصلی برگردید."
            )
        except Exception:
            logger.exception("ارسال پیام خطا به کاربر هم با شکست مواجه شد.")

    if config.OWNER_IDS:
        try:
            short_tb = tb_string[-3500:]  # محدودیت طول پیام تلگرام
            update_str = update.to_dict() if isinstance(update, Update) else str(update)
            message = (
                "⚠️ <b>خطای ربات</b>\n"
                f"<pre>update = {html.escape(str(update_str))[:1000]}</pre>\n"
                f"<pre>{html.escape(short_tb)}</pre>"
            )
            for owner_id in config.OWNER_IDS:
                await context.bot.send_message(chat_id=owner_id, text=message, parse_mode="HTML")
        except Exception:
            logger.exception("ارسال گزارش خطا به ادمین هم با شکست مواجه شد.")


def start_webapp_server() -> None:
    """اجرای پنل وب گرافیکی بخش فروشگاه در یک ترد جداگانه، همزمان با ربات تلگرام"""
    from webapp.web_server import app as flask_app

    flask_app.run(host="0.0.0.0", port=config.WEBAPP_PORT, use_reloader=False, debug=False)


def main() -> None:
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    init_db()

    application = Application.builder().token(config.BOT_TOKEN).build()

    # ثبت هندلر سراسری خطا - باید قبل از اجرای ربات ثبت شود
    application.add_error_handler(error_handler)

    application.add_handler(TypeHandler(Update, restrict_to_admins), group=-1)

    # هسته مرکزی: /start ، /menu و منوی اصلی مشترک بین همه‌ی بخش‌ها
    register_core_handlers(application)

    # --- بخش فروشگاه/فاکتور/CRM ---
    register_invoice_handlers(application)
    register_invoice_management_handlers(application)
    register_reports_handlers(application)

    from handlers.crm_handlers import register_crm_handlers
    register_crm_handlers(application)

    from handlers.product_handlers import register_product_handlers
    register_product_handlers(application)

    from handlers.settings_handlers import register_settings_handlers
    register_settings_handlers(application)

    # --- بخش ربات اینستاگرام (ادغام‌شده از پروژه‌ی دوم) ---
    register_instagram_handlers(application)
    from handlers.support_handler import register_support_handlers
    register_support_handlers(application)
    from handlers.ai_chat_handler import register_ai_chat_handlers
    register_ai_chat_handlers(application)

    # اجرای پنل وب گرافیکی (Flask) بخش فروشگاه به‌صورت پس‌زمینه همراه با ربات
    webapp_thread = threading.Thread(target=start_webapp_server, daemon=True)
    webapp_thread.start()
    logger.info("پنل وب فروشگاه روی پورت %s در حال اجراست...", config.WEBAPP_PORT)

    logger.info("ربات یکپارچه (فروشگاه + اینستاگرام) در حال اجراست...")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()



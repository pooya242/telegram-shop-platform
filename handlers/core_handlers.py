from telegram import ReplyKeyboardMarkup, KeyboardButton, Update, InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes, ConversationHandler, CallbackQueryHandler
import config
from handlers.support_handler import SUPPORT_BUTTON_TEXT

RESTRICTED_MESSAGE = (
    "🚫 اکانت شما دسترسی به این ربات را ندارد.\n"
    "در صورتی که خرید کرده‌اید، لطفاً با پشتیبانی تماس بگیرید:\n\n"
    "📞 @support_handle\n"
    "📞 @support_handle"
)


def _restricted_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([[KeyboardButton(SUPPORT_BUTTON_TEXT)]], resize_keyboard=True)

MAIN_MENU_TEXT = "🏪 **به ربات مدیریت فروشگاه خوش آمدید** 👋\nیکی از بخش‌های زیر را انتخاب کنید:"

def build_main_menu_keyboard(user_id: int) -> ReplyKeyboardMarkup:
    """ساخت کیبورد اصلی به‌صورت ریپلای کیبورد دائمی"""
    keyboard = [
        [KeyboardButton("📊 داشبورد گرافیکی", web_app=WebAppInfo(url=config.get_webapp_url()))],
        [KeyboardButton("🧾 فاکتور"), KeyboardButton("📋 مدیریت فاکتورها")],
        [KeyboardButton("📊 گزارش‌های مالی"), KeyboardButton("👥 مشتریان (CRM)")],
        [KeyboardButton("📦 محصولات و انبار"), KeyboardButton("📸 ربات اینستاگرام")],
        [KeyboardButton("💬 پشتیبانی هوشمند")],
        [KeyboardButton("🤖 چت با هوش مصنوعی")],
    ]
    if config.is_admin(user_id):
        keyboard.append([KeyboardButton("⚙️ تنظیمات")])
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True, is_persistent=True)

async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.clear()
    if update.message:
        await update.message.reply_text(
            MAIN_MENU_TEXT,
            reply_markup=build_main_menu_keyboard(update.effective_user.id),
            parse_mode="Markdown",
        )

async def open_instagram_module(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    from instagram.instagram_handlers import MAIN_MENU_KEYBOARD, MENU_NEW, MENU_HISTORY, MENU_SCHEDULED, MENU_PRODUCTS, MENU_PROFILE, MENU_LIKES_VIEWS, MENU_AUTO_COMMENT, MENU_DIRECT_REPORT
    context.user_data.clear()
    text = (
        "📸 ماژول ربات اینستاگرام\n\n"
        f"{MENU_NEW} — شروع یه پست تازه (عکس + توضیح)\n"
        f"{MENU_HISTORY} — آخرین پست‌های منتشرشده\n"
        f"{MENU_SCHEDULED} — پست‌هایی که هنوز منتشر نشدن\n"
        f"{MENU_PRODUCTS} — آرشیو محصولات قبلی\n"
        f"{MENU_PROFILE} — دیدن/تنظیم زمینه‌ی ثابت\n"
        f"{MENU_LIKES_VIEWS} — وضعیت لایک و ویو\n"
        f"{MENU_AUTO_COMMENT} — پاسخ‌گویی خودکار کامنت‌ها\n"
        f"{MENU_DIRECT_REPORT} — گزارش دایرکت\n\n"
    )
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.message.delete()
        await context.bot.send_message(update.effective_chat.id, text, reply_markup=MAIN_MENU_KEYBOARD)
    else:
        await update.message.reply_text(text, reply_markup=MAIN_MENU_KEYBOARD)

async def show_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    keyboard = build_main_menu_keyboard(update.effective_user.id)
    if query.message.photo:
        await query.message.delete()
        await context.bot.send_message(chat_id=update.effective_chat.id, text=MAIN_MENU_TEXT, reply_markup=keyboard, parse_mode="Markdown")
    else:
        await query.message.delete()
        await context.bot.send_message(chat_id=update.effective_chat.id, text=MAIN_MENU_TEXT, reply_markup=keyboard, parse_mode="Markdown")

async def home_button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    if update.message:
        if config.is_admin(update.effective_user.id):
            await update.message.reply_text(
                MAIN_MENU_TEXT,
                reply_markup=build_main_menu_keyboard(update.effective_user.id),
                parse_mode="Markdown",
            )
        else:
            await update.message.reply_text(RESTRICTED_MESSAGE, reply_markup=_restricted_keyboard())
    return ConversationHandler.END


def register_core_handlers(application: Application) -> None:
    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(CommandHandler("menu", start_command))
    application.add_handler(CallbackQueryHandler(show_main_menu, pattern="^main_menu$"))
    application.add_handler(MessageHandler(filters.Regex("^📸 ربات اینستاگرام$"), open_instagram_module))
    
    application.add_handler(CallbackQueryHandler(open_instagram_module, pattern="^open_instagram_module$"))
    application.add_handler(MessageHandler(filters.Regex("^🏠 منوی اصلی$"), home_button_handler), group=1)



"""
پشتیبانی هوشمند بات — با استفاده از همون سرویس هوش مصنوعی که برای کپشن
اینستاگرام استفاده می‌شه (متغیرهای AI_API_KEY / AI_API_URL / AI_MODEL که
از قبل توی .env هستن). این ماژول فقط *راهنمایی متنی* می‌ده و هیچ کاری
مستقیم روی دیتابیس/فاکتورها انجام نمی‌ده.
"""

import os
import logging

from dotenv import load_dotenv
load_dotenv()

import requests
from telegram import Update, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import (
    Application,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

logger = logging.getLogger(__name__)

AI_API_KEY = os.environ.get("AI_API_KEY")
AI_API_URL = os.environ.get("AI_API_URL")
AI_MODEL = os.environ.get("AI_MODEL")

SUPPORT_BUTTON_TEXT = "💬 پشتیبانی هوشمند"
HOME_BUTTON_TEXT = "🏠 منوی اصلی"

SUPPORT_CHATTING = 1

SUPPORT_SYSTEM_PROMPT = """
تو دستیار پشتیبانیِ یک ربات تلگرامی مدیریت فروشگاه هستی. کارت اینه که فقط
به کاربر توضیح بدی این ربات چه امکاناتی داره و چطور ازش استفاده کنه. تو
نمی‌تونی مستقیم کاری (ساخت فاکتور، تغییر محصول، حذف چیزی) انجام بدی؛ فقط
راهنمایی می‌کنی کاربر خودش از کدوم دکمه/بخش استفاده کنه.

امکانات ربات:
1. 🧾 فاکتور: ساخت فاکتور جدید برای مشتری با انتخاب محصول، تعداد، تخفیف و
   هزینه‌ی ارسال.
2. 📋 مدیریت فاکتورها: دیدن، ویرایش یا لغو فاکتورهای قبلی.
3. 📊 گزارش‌های مالی: گزارش درآمد، پرفروش‌ترین و کم‌فروش‌ترین محصولات،
   مجموع تخفیف‌ها و هزینه‌های ارسال، برای بازه‌های زمانی امروز/دیروز/
   ۷ روز اخیر/این ماه/بازه‌ی دلخواه.
4. 👥 مشتریان (CRM): ثبت اطلاعات مشتری‌ها، یادداشت‌گذاری، دیدن تاریخچه‌ی
   خرید هرکدوم.
5. 📦 محصولات و انبار: افزودن/ویرایش محصول، قیمت، موجودی انبار.
6. 📸 ربات اینستاگرام: آپلود عکس محصول، تولید خودکار کپشن با هوش مصنوعی،
   زمان‌بندی و انتشار پست در صفحه‌ی اینستاگرام فروشگاه.
7. ⚙️ تنظیمات (فقط ادمین اصلی فروشگاه): تنظیمات کلی ربات.

اگه سوالی پرسیدن که خارج از این چارچوبه یا جوابش رو نمی‌دونی، صادقانه بگو
نمی‌دونی، و دقیقاً همین دو خط رو (بدون تغییر) ته پیامت اضافه کن:
📞 پشتیبانی: @support_handle
📞 پشتیبانی: @support_handle
پاسخ‌ها رو کوتاه، دوستانه، و به فارسی محاوره‌ای بده — نه رسمی و نه طولانی.
""".strip()


import threading
_keys_lock = threading.Lock()
_working_keys = []

def _get_api_keys() -> list:
    global _working_keys
    raw = os.environ.get("AI_API_KEY") or AI_API_KEY or ""
    all_keys = [k.strip() for k in raw.split(",") if k.strip()]
    with _keys_lock:
        if not _working_keys or set(_working_keys) != set(all_keys):
            _working_keys = list(all_keys)
        return list(_working_keys)

def _mark_key_failed(failed_key: str):
    global _working_keys
    with _keys_lock:
        if failed_key in _working_keys:
            _working_keys.remove(failed_key)
            _working_keys.append(failed_key)

def _call_support_ai(user_message: str) -> str:
    keys = _get_api_keys()
    if not keys:
        raise ValueError("کلید هوش مصنوعی (AI_API_KEY) تنظیم نشده است.")

    payload = {
        "model": AI_MODEL,
        "messages": [
            {"role": "system", "content": SUPPORT_SYSTEM_PROMPT},
            {"role": "user", "content": user_message},
        ],
        "temperature": 0.4,
    }

    last_error = None
    for key in keys:
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        try:
            resp = requests.post(AI_API_URL, json=payload, headers=headers, timeout=75)
            if resp.ok:
                data = resp.json()
                text = data["choices"][0]["message"]["content"].strip()
                import re
                return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
            else:
                try:
                    detail = resp.json()
                except Exception:
                    detail = resp.text[:120]
                last_error = f"کد {resp.status_code}: {detail}"
                logger.warning(f"کلید هوش مصنوعی ({key[:10]}...) خطا داد: {last_error}. در حال چرخش به کلید بعدی...")
                _mark_key_failed(key)
        except Exception as e:
            last_error = str(e)
            logger.warning(f"خطای درخواست با کلید ({key[:10]}...): {e}. در حال چرخش به کلید بعدی...")
            _mark_key_failed(key)

    raise RuntimeError(f"همه کلیدهای هوش مصنوعی شکست خوردند. آخرین خطا: {last_error}")


def _support_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup([[KeyboardButton(HOME_BUTTON_TEXT)]], resize_keyboard=True)


async def start_support(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["in_support_chat"] = True
    await update.message.reply_text(
        "💬 سلام! من دستیار پشتیبانی این ربات هستم.\n"
        "هر سوالی درباره‌ی نحوه‌ی کار با ربات داری بپرس (مثلاً «چطور فاکتور بسازم؟»).\n"
        "برای خروج، «🏠 منوی اصلی» رو بزن.",
        reply_markup=_support_keyboard(),
    )
    return SUPPORT_CHATTING


async def handle_support_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_text = update.message.text.strip()
    thinking_msg = await update.message.reply_text("⏳ در حال بررسی...")
    try:
        answer = _call_support_ai(user_text)
        # یه لایه‌ی اطمینان اضافه: اگه هوش مصنوعی گفت نمی‌دونه ولی یادش رفت
        # آیدی پشتیبانی رو بذاره، خودمون دستی اضافه می‌کنیم.
        if ("نمی‌دونم" in answer or "نمیدونم" in answer or "ادمین" in answer) \
                and "@support_handle" not in answer:
            answer += "\n\n📞 پشتیبانی: @support_handle\n📞 پشتیبانی: @support_handle"
    except Exception as e:
        logger.error(f"خطای پشتیبانی هوشمند: {e}")
        answer = "⚠️ الان نمی‌تونم جواب بدم، لطفاً چند لحظه دیگه دوباره امتحان کن یا با ادمین در ارتباط باش."
    await thinking_msg.edit_text(answer)
    return SUPPORT_CHATTING


async def exit_support(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    # عمداً هیچ پیامی اینجا فرستاده نمی‌شه: هندلر سراسری «🏠 منوی اصلی» توی
    # core_handlers.py (group=1) به‌طور مستقل همون لحظه پیام منو رو می‌فرسته.
    # اگه اینجا هم پیام بفرستیم، دقیقاً همون باگِ «پیام دوبار» رخ می‌ده که
    # قبلاً توی ماژول اینستاگرام دیدیم و فیکس کردیم.
    context.user_data["in_support_chat"] = False
    return ConversationHandler.END


def register_support_handlers(application: Application) -> None:
    """این تابع باید داخل main.py صدا زده بشه (مثل بقیه‌ی register_* ها)."""
    conv = ConversationHandler(
        entry_points=[
            MessageHandler(filters.Regex(f"^{SUPPORT_BUTTON_TEXT}$"), start_support)
        ],
        states={
            SUPPORT_CHATTING: [
                MessageHandler(filters.Regex(f"^{HOME_BUTTON_TEXT}$"), exit_support),
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_support_message),
            ],
        },
        fallbacks=[
            MessageHandler(filters.Regex(f"^{HOME_BUTTON_TEXT}$"), exit_support)
        ],
        per_message=False,
    )
    application.add_handler(conv)



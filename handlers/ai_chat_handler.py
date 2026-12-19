"""
چت آزاد با هوش مصنوعی — برخلاف پشتیبانی هوشمند (که فقط درباره‌ی خودِ بات
جواب می‌ده)، این بخش یه چت‌بات عمومیه، شبیه ChatGPT، برای هر موضوعی.
از همون سرویس هوش مصنوعی پروژه (AI_API_KEY / AI_API_URL / AI_MODEL که
از قبل توی .env هستن) استفاده می‌کنه.
"""

import os
import logging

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

AI_CHAT_BUTTON_TEXT = "🤖 چت با هوش مصنوعی"
HOME_BUTTON_TEXT = "🏠 منوی اصلی"
CLEAR_BUTTON_TEXT = "🧹 شروع گفتگوی جدید"

AI_CHATTING = 1

# فقط برای جلوگیری از سنگین شدن بیش‌ازحد پیام‌ها به هوش مصنوعی، آخرین
# چند پیام رد و بدل شده رو نگه می‌داریم، نه کل تاریخچه‌ی بی‌نهایت.
MAX_HISTORY_MESSAGES = 12

AI_CHAT_SYSTEM_PROMPT = """
تو یه دستیار هوش مصنوعی عمومی هستی، شبیه ChatGPT، داخل یک ربات تلگرامی.
می‌تونی درباره‌ی هر موضوعی (نه فقط چیزهای مرتبط با فروشگاه) با کاربر
صحبت کنی: سوال عمومی، برنامه‌نویسی، ترجمه، نوشتن متن، مشورت، و غیره.
پاسخ‌ها رو مفید، دقیق و به فارسی روان بده؛ اگه سوال به زبان دیگه‌ای
پرسیده شد، به همون زبان جواب بده.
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

def _call_ai_chat(history: list[dict]) -> str:
    keys = _get_api_keys()
    if not keys:
        raise ValueError("کلید هوش مصنوعی (AI_API_KEY) تنظیم نشده است.")

    payload = {
        "model": AI_MODEL,
        "messages": [{"role": "system", "content": AI_CHAT_SYSTEM_PROMPT}] + history,
        "temperature": 0.7,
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


def _chat_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [[KeyboardButton(CLEAR_BUTTON_TEXT)], [KeyboardButton(HOME_BUTTON_TEXT)]],
        resize_keyboard=True,
    )


async def start_ai_chat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["ai_chat_history"] = []
    await update.message.reply_text(
        "🤖 سلام! هر چی دوست داری بپرس، درباره‌ی هر موضوعی.\n"
        "برای شروع یه گفتگوی تازه «🧹 شروع گفتگوی جدید» رو بزن.\n"
        "برای خروج «🏠 منوی اصلی» رو بزن.",
        reply_markup=_chat_keyboard(),
    )
    return AI_CHATTING


async def clear_ai_chat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["ai_chat_history"] = []
    await update.message.reply_text("🧹 گفتگوی قبلی پاک شد. یه سوال تازه بپرس.")
    return AI_CHATTING


async def handle_ai_chat_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_text = update.message.text.strip()
    history: list[dict] = context.user_data.setdefault("ai_chat_history", [])
    history.append({"role": "user", "content": user_text})

    thinking_msg = await update.message.reply_text("⏳ در حال فکر کردن...")
    try:
        answer = _call_ai_chat(history)
        history.append({"role": "assistant", "content": answer})
        # فقط آخرین چند پیام رو نگه می‌داریم تا حجم درخواست زیاد نشه
        if len(history) > MAX_HISTORY_MESSAGES:
            context.user_data["ai_chat_history"] = history[-MAX_HISTORY_MESSAGES:]
    except Exception as e:
        logger.error(f"خطای چت هوش مصنوعی: {e}")
        answer = "⚠️ الان نمی‌تونم جواب بدم، لطفاً چند لحظه دیگه دوباره امتحان کن."
    await thinking_msg.edit_text(answer)
    return AI_CHATTING


async def exit_ai_chat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    # عمداً هیچ پیامی اینجا فرستاده نمی‌شه: هندلر سراسری «🏠 منوی اصلی» توی
    # core_handlers.py (group=1) به‌طور مستقل پیام منو رو می‌فرسته. اگه اینجا
    # هم بفرستیم، باگِ «پیام دوبار» تکرار می‌شه.
    context.user_data.pop("ai_chat_history", None)
    return ConversationHandler.END


def register_ai_chat_handlers(application: Application) -> None:
    """این تابع باید داخل main.py صدا زده بشه (مثل بقیه‌ی register_* ها)."""
    conv = ConversationHandler(
        entry_points=[
            MessageHandler(filters.Regex(f"^{AI_CHAT_BUTTON_TEXT}$"), start_ai_chat)
        ],
        states={
            AI_CHATTING: [
                MessageHandler(filters.Regex(f"^{HOME_BUTTON_TEXT}$"), exit_ai_chat),
                MessageHandler(filters.Regex(f"^{CLEAR_BUTTON_TEXT}$"), clear_ai_chat),
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_ai_chat_message),
            ],
        },
        fallbacks=[
            MessageHandler(filters.Regex(f"^{HOME_BUTTON_TEXT}$"), exit_ai_chat)
        ],
        per_message=False,
    )
    application.add_handler(conv)



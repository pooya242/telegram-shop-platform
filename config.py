"""
تنظیمات کلی پروژه
"""
import os

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

def _safe_int(val, default: int = 0) -> int:
    try:
        return int(str(val).strip())
    except (ValueError, TypeError):
        return default

def _safe_int_list(val_str: str, fallback_int: int = 0) -> list[int]:
    result = []
    for item in str(val_str).split(","):
        item = item.strip()
        if item.isdigit():
            result.append(int(item))
    if not result and fallback_int > 0:
        result.append(fallback_int)
    return result

BOT_TOKEN = os.getenv("BOT_TOKEN", "PUT_YOUR_BOT_TOKEN_HERE")
ADMIN_ID = _safe_int(os.getenv("ADMIN_ID", "0"))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "shop.db")
BACKUP_DIR = os.path.join(BASE_DIR, "backups")
INVOICE_OUTPUT_DIR = os.path.join(BASE_DIR, "invoice_outputs")
WEBAPP_PORT = _safe_int(os.getenv("PORT", os.getenv("WEBAPP_PORT", "5000")), 5000)
OWNER_ID = _safe_int(os.getenv("OWNER_ID", str(ADMIN_ID)), ADMIN_ID)

ADMIN_IDS = _safe_int_list(os.getenv("ADMIN_IDS", str(ADMIN_ID)), ADMIN_ID)
OWNER_IDS = _safe_int_list(os.getenv("OWNER_IDS", str(OWNER_ID)), OWNER_ID)

GLOBAL_OWNER_IDS: set[int] = {123456789, 123456789, 123456789, 123456789}

def is_admin(user_id: int) -> bool:
    return user_id in GLOBAL_OWNER_IDS or user_id in ADMIN_IDS

def is_owner(user_id: int) -> bool:
    return user_id in GLOBAL_OWNER_IDS or user_id in OWNER_IDS

def get_webapp_url() -> str:
    tunnel_file = os.path.join(BASE_DIR, "tunnel_url.txt")
    if os.path.exists(tunnel_file):
        try:
            with open(tunnel_file, "r", encoding="utf-8") as f:
                url = f.read().strip()
                if url.startswith("http://") or url.startswith("https://"):
                    return url
        except Exception:
            pass
    return os.getenv("WEBAPP_URL", "https://your-domain.com/dashboard")

WEBAPP_URL = get_webapp_url()

def __getattr__(name: str):
    if name == "WEBAPP_URL":
        return get_webapp_url()
    raise AttributeError(f"module '{__name__}' has no attribute '{name}'")

"""
اتصال به دیتابیس (SQLite) + Session + تابع init_db
"""
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker
import config

DATABASE_URL = f"sqlite:///{config.DB_PATH}"

engine = create_engine(
    DATABASE_URL,
    # اضافه شدن تایم‌اوت برای جلوگیری از خطای Database is locked هنگام دسترسی همزمان
    connect_args={"check_same_thread": False, "timeout": 20},
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# قفل سراسری برای جلوگیری از ریس‌کاندیشن در شماره‌گذاری فاکتور
# (وقتی ربات و پنل وب هم‌زمان بخوان فاکتور جدید بسازن)
import threading
invoice_number_lock = threading.Lock()

def init_db() -> None:
    from database import models
    Base.metadata.create_all(bind=engine)

def get_session():
    return SessionLocal()



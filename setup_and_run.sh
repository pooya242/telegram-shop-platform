#!/bin/bash
# ==============================================================================
# اسکریپت راه‌اندازی و اجرای خودکار تک‌دستوری پروژه RP-SHOP روی سرور لینوکس
# استفاده:
#   sudo bash setup_and_run.sh
# ==============================================================================

set -e

# بررسی دسترسی روت
if [ "$EUID" -ne 0 ]; then
  echo "❌ لطفاً این اسکریپت را با دسترسی root یا sudo اجرا کنید:"
  echo "   sudo bash $0"
  exit 1
fi

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
echo "=================================================="
echo "🚀 در حال راه‌اندازی پروژه RP-SHOP در مسیر:"
echo "   $PROJECT_DIR"
echo "=================================================="

# گام ۱: نصب بسته‌های پیش‌نیاز سیستمی
echo "📦 ۱. بررسی و نصب پیش‌نیازهای سیستمی (Python, Pip, Curl)..."
if command -v apt-get &> /dev/null; then
    apt-get update -y
    apt-get install -y python3 python3-venv python3-pip curl wget libgl1
elif command -v yum &> /dev/null; then
    yum install -y python3 python3-pip curl wget
fi

# گام ۲: نصب cloudflared در صورت عدم وجود
echo "☁️ ۲. بررسی و نصب باینری Cloudflared..."
if ! command -v cloudflared &> /dev/null && [ ! -f "/usr/local/bin/cloudflared" ]; then
    ARCH="$(uname -m)"
    CF_ARCH="amd64"
    if [ "$ARCH" = "aarch64" ] || [ "$ARCH" = "arm64" ]; then
        CF_ARCH="arm64"
    fi
    echo "در حال دانلود cloudflared برای معماری $CF_ARCH..."
    curl -L "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${CF_ARCH}" -o /usr/local/bin/cloudflared
    chmod +x /usr/local/bin/cloudflared
    echo "✅ باینری cloudflared با موفقیت در /usr/local/bin/cloudflared نصب شد."
else
    echo "✅ باینری cloudflared از قبل موجود است."
fi

# گام ۳: ساخت محیط مجازی پایتون
echo "🐍 ۳. راه‌اندازی محیط مجازی Python (venv)..."
VENV_DIR="$PROJECT_DIR/venv"
if [ ! -d "$VENV_DIR" ]; then
    python3 -m venv "$VENV_DIR"
fi

"$VENV_DIR/bin/pip" install --upgrade pip
"$VENV_DIR/bin/pip" install -r "$PROJECT_DIR/requirements.txt"

# گام ۴: ایجاد فایل .env در صورت نبود
if [ ! -f "$PROJECT_DIR/.env" ]; then
    echo "⚙️ ۴. ایجاد فایل .env اولیه از روی نمونه..."
    cp "$PROJECT_DIR/.env.example" "$PROJECT_DIR/.env"
fi

# گام ۵: ساخت و راه‌اندازی دیتابیس خام (صفر کیلومتر)
echo "🗄 ۵. بررسی و آماده‌سازی دیتابیس خام SQLite..."
"$VENV_DIR/bin/python" -c "
import sys
sys.path.insert(0, '$PROJECT_DIR')
from database.db import init_db
init_db()
print('✅ دیتابیس خام با موفقیت بررسی و ایجاد شد.')
"

# اطمینان از وجود پوشه‌های خروجی
mkdir -p "$PROJECT_DIR/backups"
mkdir -p "$PROJECT_DIR/invoice_outputs"
mkdir -p "$PROJECT_DIR/webapp/static/uploads"
chmod -R 755 "$PROJECT_DIR/backups" "$PROJECT_DIR/invoice_outputs" "$PROJECT_DIR/webapp/static/uploads"

# گام ۶: تولید سرویس‌های systemd
echo "⚙️ ۶. ساخت سرویس‌های systemd..."

# ۱. سرویس اصلی ربات و وب‌سرور
cat <<EOF > /etc/systemd/system/rp-shop.service
[Unit]
Description=RP-SHOP Integrated Telegram Bot and WebApp
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=$PROJECT_DIR
ExecStart=$PROJECT_DIR/venv/bin/python $PROJECT_DIR/main.py
Restart=always
RestartSec=5
StandardOutput=journal
StandardError=journal
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF

# ۲. سرویس نگهبان تانل کلادفلیر
cat <<EOF > /etc/systemd/system/rp-shop-tunnel.service
[Unit]
Description=RP-SHOP Cloudflare Quick Tunnel Watchdog
After=network.target rp-shop.service
Wants=rp-shop.service

[Service]
Type=simple
User=root
WorkingDirectory=$PROJECT_DIR
ExecStart=$PROJECT_DIR/venv/bin/python $PROJECT_DIR/tunnel_watchdog.py
Restart=always
RestartSec=5
StandardOutput=journal
StandardError=journal
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF

# گام ۷: فعال‌سازی و استارت با systemd
echo "🔄 ۷. بارگذاری مجدد و راه‌اندازی سرویس‌ها..."
systemctl daemon-reload
systemctl enable rp-shop.service rp-shop-tunnel.service
systemctl restart rp-shop.service
systemctl restart rp-shop-tunnel.service

echo ""
echo "=================================================="
echo "🎉 تبریک! پروژه RP-SHOP با موفقیت مستقر و اجرا شد."
echo "=================================================="
echo "وضعیت سرویس ربات:      systemctl status rp-shop"
echo "وضعیت سرویس تانل:      systemctl status rp-shop-tunnel"
echo "لاگ‌های زنده ربات:     journalctl -u rp-shop -f"
echo "لاگ‌های زنده تانل:     journalctl -u rp-shop-tunnel -f"
echo "مدیریت آسان با دستور:   bash manage.sh"
echo "=================================================="

# صبر برای استخراج اولیه آدرس تانل
echo "در حال دریافت آدرس فعال تانل کلادفلیر..."
sleep 6
if [ -f "$PROJECT_DIR/tunnel_url.txt" ]; then
    LIVE_URL="$(cat "$PROJECT_DIR/tunnel_url.txt")"
    echo "🌐 آدرس عمومی وب‌اپلیکیشن: $LIVE_URL"
else
    echo "ℹ️ تانل در حال اتصال است. برای مشاهده آدرس دستور زیر را بزنید:"
    echo "   bash manage.sh url"
fi

#!/bin/bash
# ==============================================================================
# اسکریپت مدیریت و بررسی وضعیت پروژه RP-SHOP
# ==============================================================================

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMMAND="${1:-status}"

case "$COMMAND" in
    status)
        echo "=== وضعیت سرویس ربات و وب‌اپ (rp-shop) ==="
        systemctl status rp-shop --no-pager
        echo ""
        echo "=== وضعیت سرویس تانل کلادفلیر (rp-shop-tunnel) ==="
        systemctl status rp-shop-tunnel --no-pager
        echo ""
        if [ -f "$PROJECT_DIR/tunnel_url.txt" ]; then
            echo "🌐 آدرس فعال تانل: $(cat "$PROJECT_DIR/tunnel_url.txt")"
        fi
        ;;
    restart)
        echo "در حال راه‌اندازی مجدد سرویس‌ها..."
        sudo systemctl restart rp-shop rp-shop-tunnel
        echo "✅ سرویس‌ها مجدداً راه‌اندازی شدند."
        ;;
    start)
        echo "در حال شروع سرویس‌ها..."
        sudo systemctl start rp-shop rp-shop-tunnel
        echo "✅ سرویس‌ها روشن شدند."
        ;;
    stop)
        echo "در حال متوقف کردن سرویس‌ها..."
        sudo systemctl stop rp-shop rp-shop-tunnel
        echo "⏸️ سرویس‌ها خاموش شدند."
        ;;
    logs)
        echo "در حال نمایش لاگ‌های زنده ربات (Ctrl+C برای خروج)..."
        journalctl -u rp-shop -f
        ;;
    tunnel-logs)
        echo "در حال نمایش لاگ‌های زنده نگهبان تانل (Ctrl+C برای خروج)..."
        journalctl -u rp-shop-tunnel -f
        ;;
    url)
        if [ -f "$PROJECT_DIR/tunnel_url.txt" ]; then
            CURRENT_URL="$(cat "$PROJECT_DIR/tunnel_url.txt")"
            echo "🌐 آدرس زنده وب‌اپلیکیشن: $CURRENT_URL"
            echo "در حال بررسی سلامت اتصال..."
            curl -s -o /dev/null -w "کد وضعیت HTTP: %{http_code}\n" "$CURRENT_URL/health" || echo "عدم دسترسی"
        else
            echo "⚠️ هنوز آدرس تانل در tunnel_url.txt ثبت نشده است."
        fi
        ;;
    *)
        echo "راهنمای استفاده از manage.sh:"
        echo "  bash manage.sh status       نمایش وضعیت سرویس‌ها"
        echo "  bash manage.sh restart      ریستارت ربات و تانل"
        echo "  bash manage.sh start        روشن کردن سرویس‌ها"
        echo "  bash manage.sh stop         خاموش کردن سرویس‌ها"
        echo "  bash manage.sh logs         مشاهده لاگ‌های ربات"
        echo "  bash manage.sh tunnel-logs  مشاهده لاگ‌های تانل"
        echo "  bash manage.sh url          مشاهده آدرس زنده وب‌اپ"
        ;;
esac

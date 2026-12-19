import os
import asyncio
import threading
import zipfile
import tempfile
from datetime import datetime
import requests
from flask import Flask, redirect, render_template, request, jsonify, send_file, after_this_request
from werkzeug.utils import secure_filename
from sqlalchemy import func, or_
import config
from database.db import get_session, invoice_number_lock
from database.models import Invoice, Customer, Product, InvoiceStatus, InvoiceItem, DiscountType, PaymentStatus, Payment, Setting
from sqlalchemy.orm import joinedload
from datetime import timedelta
from utils.invoice_file import generate_invoice_pdf
from instagram import post_history_store, shop_profile_store, buffer_publisher, publitio_host
from instagram.instagram_handlers import BUFFER_API_KEY

# فرض: این استقرار تک‌فروشگاهیه؛ chat_id داده‌های اینستاگرام همون ادمین اصلیه
INSTAGRAM_CHAT_ID = config.ADMIN_ID

app = Flask(__name__, static_folder='static', template_folder='templates')


@app.route('/')
def index():
    return redirect('/dashboard')


@app.route('/health')
def health_check():
    return "Bot and Web Server are running perfectly!", 200


@app.route('/dashboard')
def dashboard():
    session = get_session()
    try:
        total_customers = session.query(Customer).count()
        total_revenue = session.query(func.sum(Invoice.total_amount))\
                               .filter(Invoice.status == InvoiceStatus.final).scalar() or 0

        low_stock_products = session.query(Product)\
                                    .filter(Product.stock_qty <= Product.low_stock_threshold).all()

        recent_invoices = session.query(Invoice)\
                                 .order_by(Invoice.created_at.desc()).limit(5).all()

        return render_template('dashboard.html',
                               customers=total_customers,
                               revenue=total_revenue,
                               low_stock=low_stock_products,
                               recent_invoices=recent_invoices)
    finally:
        session.close()


@app.route('/products')
def products_page():
    return render_template('products.html')


# ---------- Phase 1: Products API ----------

def _product_to_dict(p):
    return {
        'id': p.id,
        'name': p.name,
        'unit_price': p.unit_price,
        'stock_qty': p.stock_qty,
        'low_stock_threshold': p.low_stock_threshold,
    }


@app.route('/api/products', methods=['GET'])
def api_products_list():
    session = get_session()
    try:
        products = session.query(Product).order_by(Product.name.asc()).all()
        return jsonify({'ok': True, 'products': [_product_to_dict(p) for p in products]})
    finally:
        session.close()


@app.route('/api/products/bulk', methods=['POST'])
def api_products_bulk_add():
    data = request.get_json(silent=True) or {}
    items = data.get('items')

    if not isinstance(items, list) or not items:
        return jsonify({'ok': False, 'error': 'هیچ محصولی ارسال نشده است.'}), 400

    session = get_session()
    added = 0
    row_errors = []
    try:
        for idx, item in enumerate(items, start=1):
            if not isinstance(item, dict):
                row_errors.append(f'ردیف {idx}: قالب نامعتبر')
                continue

            name = str(item.get('name', '')).strip()
            price_raw = item.get('unit_price')
            qty_raw = item.get('stock_qty', 0)

            if not name:
                row_errors.append(f'ردیف {idx}: نام خالی است')
                continue
            try:
                price = float(price_raw)
                qty = int(float(qty_raw)) if qty_raw not in (None, '') else 0
            except (TypeError, ValueError):
                row_errors.append(f'ردیف {idx} ({name}): قیمت یا تعداد نامعتبر')
                continue
            if price < 0 or qty < 0:
                row_errors.append(f'ردیف {idx} ({name}): مقدار نمی‌تواند منفی باشد')
                continue

            session.add(Product(name=name, unit_price=price, stock_qty=qty))
            added += 1

        session.commit()
        return jsonify({'ok': True, 'added': added, 'errors': row_errors})
    except Exception as e:
        session.rollback()
        return jsonify({'ok': False, 'error': f'خطای سرور: {e}'}), 500
    finally:
        session.close()


@app.route('/api/products/<int:product_id>', methods=['PATCH'])
def api_product_update(product_id):
    data = request.get_json(silent=True) or {}
    allowed = {'name', 'unit_price', 'stock_qty', 'low_stock_threshold'}
    updates = {k: v for k, v in data.items() if k in allowed}
    if not updates:
        return jsonify({'ok': False, 'error': 'هیچ فیلد معتبری برای ویرایش ارسال نشده.'}), 400

    session = get_session()
    try:
        product = session.query(Product).filter(Product.id == product_id).first()
        if not product:
            return jsonify({'ok': False, 'error': 'محصول پیدا نشد.'}), 404

        if 'name' in updates:
            name = str(updates['name']).strip()
            if not name:
                return jsonify({'ok': False, 'error': 'نام نمی‌تواند خالی باشد.'}), 400
            product.name = name
        if 'unit_price' in updates:
            product.unit_price = float(updates['unit_price'])
        if 'stock_qty' in updates:
            product.stock_qty = int(float(updates['stock_qty']))
        if 'low_stock_threshold' in updates:
            product.low_stock_threshold = int(float(updates['low_stock_threshold']))

        session.commit()
        return jsonify({'ok': True, 'product': _product_to_dict(product)})
    except (TypeError, ValueError):
        session.rollback()
        return jsonify({'ok': False, 'error': 'مقدار ارسالی نامعتبر است.'}), 400
    except Exception as e:
        session.rollback()
        return jsonify({'ok': False, 'error': f'خطای سرور: {e}'}), 500
    finally:
        session.close()


@app.route('/api/products/<int:product_id>', methods=['DELETE'])
def api_product_delete(product_id):
    session = get_session()
    try:
        product = session.query(Product).filter(Product.id == product_id).first()
        if not product:
            return jsonify({'ok': False, 'error': 'محصول پیدا نشد.'}), 404
        session.delete(product)
        session.commit()
        return jsonify({'ok': True})
    except Exception as e:
        session.rollback()
        return jsonify({'ok': False, 'error': f'خطای سرور: {e}'}), 500
    finally:
        session.close()


@app.route('/api/products/bulk-price', methods=['POST'])
def api_products_bulk_price():
    data = request.get_json(silent=True) or {}
    ids = data.get('ids')
    mode = data.get('mode')       # 'percent' | 'amount'
    op = data.get('op')           # 'increase' | 'decrease'
    value_raw = data.get('value')

    if not isinstance(ids, list) or not ids:
        return jsonify({'ok': False, 'error': 'محصولی انتخاب نشده.'}), 400
    if mode not in ('percent', 'amount') or op not in ('increase', 'decrease'):
        return jsonify({'ok': False, 'error': 'حالت تغییر قیمت نامعتبر است.'}), 400
    try:
        value = float(value_raw)
        if value < 0:
            raise ValueError()
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'مقدار نامعتبر است.'}), 400

    session = get_session()
    try:
        products = session.query(Product).filter(Product.id.in_(ids)).all()
        for p in products:
            if mode == 'percent':
                delta = p.unit_price * (value / 100.0)
            else:
                delta = value
            new_price = p.unit_price + delta if op == 'increase' else p.unit_price - delta
            p.unit_price = max(0, new_price)
        session.commit()
        return jsonify({'ok': True, 'updated': len(products)})
    except Exception as e:
        session.rollback()
        return jsonify({'ok': False, 'error': f'خطای سرور: {e}'}), 500
    finally:
        session.close()


# ---------- Phase 2: Invoice creation ----------

@app.route('/invoice')
def invoice_page():
    return render_template('invoice.html')


def _customer_to_dict(c):
    return {'id': c.id, 'full_name': c.full_name, 'phone': c.phone}


@app.route('/api/customers', methods=['GET'])
def api_customers_search():
    q = (request.args.get('q') or '').strip()
    sort = request.args.get('sort')  # None | 'top'

    session = get_session()
    try:
        query = session.query(Customer).options(joinedload(Customer.invoices))
        if q:
            like = f'%{q}%'
            query = query.filter(or_(Customer.full_name.like(like), Customer.phone.like(like)))

        if sort == 'top':
            customers = query.all()
            customers.sort(key=lambda c: _customer_total_spent(c), reverse=True)
        elif q:
            customers = query.order_by(Customer.full_name.asc()).limit(20).all()
        else:
            customers = query.order_by(Customer.full_name.asc()).all()

        return jsonify({'ok': True, 'customers': [_customer_full_dict(c) for c in customers]})
    finally:
        session.close()


@app.route('/api/customers', methods=['POST'])
def api_customers_create():
    data = request.get_json(silent=True) or {}
    full_name = str(data.get('full_name', '')).strip()
    phone = str(data.get('phone', '')).strip() or 'ندارد'
    if not full_name:
        return jsonify({'ok': False, 'error': 'نام مشتری نمی‌تواند خالی باشد.'}), 400

    session = get_session()
    try:
        customer = Customer(full_name=full_name, phone=phone)
        session.add(customer)
        session.commit()
        session.refresh(customer)
        return jsonify({'ok': True, 'customer': _customer_to_dict(customer)})
    except Exception as e:
        session.rollback()
        return jsonify({'ok': False, 'error': f'خطای سرور: {e}'}), 500
    finally:
        session.close()


def _generate_invoice_number(session):
    setting_row = session.query(Setting).filter(Setting.key == 'invoice_prefix').first()
    prefix_base = setting_row.value if setting_row and setting_row.value else 'INV-'
    today_str = datetime.now().strftime('%Y%m%d')
    prefix = f'{prefix_base}{today_str}-'
    count_today = session.query(Invoice).filter(Invoice.invoice_number.like(f'{prefix}%')).count()
    return f'{prefix}{count_today + 1:04d}'


def _notify_low_stock(product):
    if not config.BOT_TOKEN or not config.ADMIN_ID:
        return
    try:
        text = (
            f"⚠️ هشدار سیستم انبار ⚠️\n"
            f"موجودی محصول «{product.name}» رو به اتمام است!\n"
            f"موجودی فعلی: {product.stock_qty} عدد\n"
            f"(ثبت‌شده از پنل وب)"
        )
        requests.post(
            f'https://api.telegram.org/bot{config.BOT_TOKEN}/sendMessage',
            json={'chat_id': config.ADMIN_ID, 'text': text},
            timeout=5,
        )
    except Exception:
        pass


@app.route('/api/invoices', methods=['POST'])
def api_invoice_create():
    data = request.get_json(silent=True) or {}
    customer_id = data.get('customer_id')
    items_in = data.get('items')
    shipping_cost_raw = data.get('shipping_cost', 0)
    discount_type = data.get('discount_type') or None
    discount_value_raw = data.get('discount_value', 0)

    if not customer_id:
        return jsonify({'ok': False, 'error': 'مشتری انتخاب نشده است.'}), 400
    if not isinstance(items_in, list) or not items_in:
        return jsonify({'ok': False, 'error': 'حداقل یک قلم کالا لازم است.'}), 400
    if discount_type not in (None, 'amount', 'percent'):
        return jsonify({'ok': False, 'error': 'نوع تخفیف نامعتبر است.'}), 400

    try:
        shipping_cost = float(shipping_cost_raw or 0)
        discount_value = float(discount_value_raw or 0)
        if shipping_cost < 0 or discount_value < 0:
            raise ValueError()
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'هزینه ارسال یا مقدار تخفیف نامعتبر است.'}), 400

    parsed_items = []
    for idx, it in enumerate(items_in, start=1):
        if not isinstance(it, dict):
            return jsonify({'ok': False, 'error': f'ردیف {idx}: قالب نامعتبر'}), 400
        name = str(it.get('product_name', '')).strip()
        try:
            qty = int(float(it.get('quantity')))
            price = float(it.get('unit_price'))
        except (TypeError, ValueError):
            return jsonify({'ok': False, 'error': f'ردیف {idx} ({name}): تعداد یا قیمت نامعتبر'}), 400
        if not name or qty <= 0 or price < 0:
            return jsonify({'ok': False, 'error': f'ردیف {idx}: مقادیر نامعتبر'}), 400
        raw_pid = it.get('product_id')
        try:
            product_id = int(raw_pid) if raw_pid not in (None, '') else None
        except (TypeError, ValueError):
            product_id = None
        parsed_items.append({'product_id': product_id, 'product_name': name, 'quantity': qty, 'unit_price': price, 'line_total': qty * price})

    subtotal = sum(i['line_total'] for i in parsed_items)
    total = subtotal + shipping_cost
    if discount_type == 'amount':
        total -= discount_value
    elif discount_type == 'percent':
        total -= subtotal * (discount_value / 100.0)
    total = max(total, 0)

    session = get_session()
    low_stock_products = []
    try:
        customer = session.query(Customer).filter(Customer.id == customer_id).first()
        if not customer:
            return jsonify({'ok': False, 'error': 'مشتری یافت نشد.'}), 404

        insufficient = []
        for item in parsed_items:
            if item['product_id'] is not None:
                product = session.query(Product).filter(Product.id == item['product_id']).first()
            else:
                product = session.query(Product).filter(Product.name == item['product_name']).first()
            if product and item['quantity'] > product.stock_qty:
                insufficient.append(
                    f"«{item['product_name']}»: سفارش {item['quantity']} عدد ولی موجودی انبار فقط {product.stock_qty} عدد"
                )
        if insufficient:
            return jsonify({'ok': False, 'error': 'موجودی انبار کافی نیست: ' + '؛ '.join(insufficient)}), 400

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

            for item in parsed_items:
                session.add(InvoiceItem(
                    invoice_id=invoice.id,
                    product_id=item['product_id'],
                    product_name=item['product_name'],
                    quantity=item['quantity'],
                    unit_price=item['unit_price'],
                    line_total=item['line_total'],
                ))

            for item in parsed_items:
                if item['product_id'] is not None:
                    product = session.query(Product).filter(Product.id == item['product_id']).first()
                else:
                    product = session.query(Product).filter(Product.name == item['product_name']).first()
                if product:
                    product.stock_qty -= item['quantity']
                    if product.stock_qty <= product.low_stock_threshold:
                        low_stock_products.append(product)

            session.commit()
            session.refresh(invoice)

        invoice_id = invoice.id
        invoice_number = invoice.invoice_number
    except Exception as e:
        session.rollback()
        return jsonify({'ok': False, 'error': f'خطای سرور: {e}'}), 500
    finally:
        session.close()

    for p in low_stock_products:
        _notify_low_stock(p)

    return jsonify({'ok': True, 'invoice_id': invoice_id, 'invoice_number': invoice_number, 'total_amount': total})


@app.route('/api/invoices/<int:invoice_id>/pdf', methods=['GET'])
def api_invoice_pdf(invoice_id):
    session = get_session()
    try:
        invoice = session.query(Invoice).filter(Invoice.id == invoice_id).first()
        if not invoice:
            return jsonify({'ok': False, 'error': 'فاکتور یافت نشد.'}), 404
        invoice_number = invoice.invoice_number
    finally:
        session.close()

    try:
        pdf_path = asyncio.run(generate_invoice_pdf(invoice_id))
    except Exception as e:
        return jsonify({'ok': False, 'error': f'خطا در ساخت PDF: {e}'}), 500

    if not pdf_path or not os.path.exists(pdf_path):
        return jsonify({'ok': False, 'error': 'ساخت PDF ناموفق بود.'}), 500

    return send_file(pdf_path, as_attachment=True, download_name=f'{invoice_number}.pdf')
# ---------- Phase 3: Invoice management ----------

@app.route('/invoices')
def invoices_page():
    return render_template('invoices.html')


def _invoice_list_dict(inv, paid_amount):
    return {
        'id': inv.id,
        'invoice_number': inv.invoice_number,
        'customer_name': inv.customer.full_name if inv.customer else '',
        'customer_phone': inv.customer.phone if inv.customer else '',
        'subtotal': inv.subtotal,
        'shipping_cost': inv.shipping_cost,
        'discount_type': inv.discount_type.value if inv.discount_type else None,
        'discount_value': inv.discount_value,
        'total_amount': inv.total_amount,
        'paid_amount': paid_amount,
        'remaining': max(inv.total_amount - paid_amount, 0),
        'status': inv.status.value,
        'payment_status': inv.payment_status.value,
        'created_at': inv.created_at.strftime('%Y-%m-%d %H:%M') if inv.created_at else None,
    }


@app.route('/api/invoices', methods=['GET'])
def api_invoices_list():
    status = request.args.get('status')
    payment_status = request.args.get('payment_status')
    customer_q = (request.args.get('customer') or '').strip()
    date_from = request.args.get('date_from')
    date_to = request.args.get('date_to')

    session = get_session()
    try:
        query = session.query(Invoice).join(Customer)

        if status:
            query = query.filter(Invoice.status == InvoiceStatus(status))
        if payment_status:
            query = query.filter(Invoice.payment_status == PaymentStatus(payment_status))
        if customer_q:
            like = f'%{customer_q}%'
            query = query.filter(or_(Customer.full_name.like(like), Customer.phone.like(like)))
        if date_from:
            query = query.filter(Invoice.created_at >= date_from)
        if date_to:
            query = query.filter(Invoice.created_at <= date_to + ' 23:59:59')

        invoices = query.order_by(Invoice.created_at.desc()).limit(200).all()

        result = []
        for inv in invoices:
            paid_amount = sum(p.amount for p in inv.payments)
            result.append(_invoice_list_dict(inv, paid_amount))

        return jsonify({'ok': True, 'invoices': result})
    except ValueError:
        return jsonify({'ok': False, 'error': 'فیلتر نامعتبر است.'}), 400
    finally:
        session.close()


@app.route('/api/invoices/<int:invoice_id>', methods=['GET'])
def api_invoice_detail(invoice_id):
    session = get_session()
    try:
        inv = session.query(Invoice).filter(Invoice.id == invoice_id).first()
        if not inv:
            return jsonify({'ok': False, 'error': 'فاکتور یافت نشد.'}), 404

        items = [{
            'product_name': it.product_name,
            'quantity': it.quantity,
            'unit_price': it.unit_price,
            'line_total': it.line_total,
        } for it in inv.items]

        payments = [{
            'id': p.id,
            'amount': p.amount,
            'note': p.note,
            'paid_at': p.paid_at.strftime('%Y-%m-%d %H:%M') if p.paid_at else None,
        } for p in inv.payments]

        paid_amount = sum(p['amount'] for p in payments)
        data = _invoice_list_dict(inv, paid_amount)
        data['items'] = items
        data['payments'] = payments
        return jsonify({'ok': True, 'invoice': data})
    finally:
        session.close()


@app.route('/api/invoices/<int:invoice_id>', methods=['PATCH'])
def api_invoice_update(invoice_id):
    data = request.get_json(silent=True) or {}
    session = get_session()
    try:
        inv = session.query(Invoice).filter(Invoice.id == invoice_id).first()
        if not inv:
            return jsonify({'ok': False, 'error': 'فاکتور یافت نشد.'}), 404

        if 'status' in data:
            try:
                new_status = InvoiceStatus(data['status'])
            except ValueError:
                return jsonify({'ok': False, 'error': 'وضعیت نامعتبر است.'}), 400

            old_status = inv.status
            inv.status = new_status

            if new_status == InvoiceStatus.cancelled and old_status != InvoiceStatus.cancelled:
                for item in inv.items:
                    if item.product_id is not None:
                        product = session.query(Product).filter(Product.id == item.product_id).first()
                    else:
                        product = session.query(Product).filter(Product.name == item.product_name).first()
                    if product:
                        product.stock_qty += item.quantity

        recalc_needed = False
        if 'shipping_cost' in data:
            try:
                inv.shipping_cost = float(data['shipping_cost'])
            except (TypeError, ValueError):
                return jsonify({'ok': False, 'error': 'هزینه ارسال نامعتبر است.'}), 400
            recalc_needed = True

        if 'discount_type' in data:
            dt = data['discount_type'] or None
            if dt not in (None, 'amount', 'percent'):
                return jsonify({'ok': False, 'error': 'نوع تخفیف نامعتبر است.'}), 400
            inv.discount_type = DiscountType(dt) if dt else None
            recalc_needed = True

        if 'discount_value' in data:
            try:
                inv.discount_value = float(data['discount_value'])
            except (TypeError, ValueError):
                return jsonify({'ok': False, 'error': 'مقدار تخفیف نامعتبر است.'}), 400
            recalc_needed = True

        if recalc_needed:
            total = inv.subtotal + inv.shipping_cost
            if inv.discount_type == DiscountType.amount:
                total -= inv.discount_value
            elif inv.discount_type == DiscountType.percent:
                total -= inv.subtotal * (inv.discount_value / 100.0)
            inv.total_amount = max(total, 0)

            paid_amount = sum(p.amount for p in inv.payments)
            if paid_amount <= 0:
                inv.payment_status = PaymentStatus.unpaid
            elif paid_amount >= inv.total_amount:
                inv.payment_status = PaymentStatus.paid
            else:
                inv.payment_status = PaymentStatus.partial

        session.commit()
        session.refresh(inv)
        paid_amount = sum(p.amount for p in inv.payments)
        return jsonify({'ok': True, 'invoice': _invoice_list_dict(inv, paid_amount)})
    except Exception as e:
        session.rollback()
        return jsonify({'ok': False, 'error': f'خطای سرور: {e}'}), 500
    finally:
        session.close()


@app.route('/api/invoices/<int:invoice_id>/payments', methods=['POST'])
def api_invoice_add_payment(invoice_id):
    data = request.get_json(silent=True) or {}
    try:
        amount = float(data.get('amount'))
        if amount <= 0:
            raise ValueError()
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'مبلغ پرداختی نامعتبر است.'}), 400
    note = str(data.get('note', '')).strip() or None

    session = get_session()
    try:
        inv = session.query(Invoice).filter(Invoice.id == invoice_id).first()
        if not inv:
            return jsonify({'ok': False, 'error': 'فاکتور یافت نشد.'}), 404

        session.add(Payment(invoice_id=invoice_id, amount=amount, note=note))
        session.flush()

        paid_amount = sum(p.amount for p in inv.payments) + amount
        if paid_amount >= inv.total_amount:
            inv.payment_status = PaymentStatus.paid
        elif paid_amount > 0:
            inv.payment_status = PaymentStatus.partial
        else:
            inv.payment_status = PaymentStatus.unpaid

        session.commit()
        session.refresh(inv)
        paid_amount = sum(p.amount for p in inv.payments)
        return jsonify({'ok': True, 'invoice': _invoice_list_dict(inv, paid_amount)})
    except Exception as e:
        session.rollback()
        return jsonify({'ok': False, 'error': f'خطای سرور: {e}'}), 500
    finally:
        session.close()
# ---------- Phase 4: Customers (CRM) ----------

@app.route('/customers')
def customers_page():
    return render_template('customers.html')


def _customer_total_spent(c):
    return sum(inv.total_amount for inv in c.invoices if inv.status == InvoiceStatus.final)


def _customer_full_dict(c):
    return {
        'id': c.id,
        'full_name': c.full_name,
        'phone': c.phone,
        'notes': c.notes,
        'total_invoices': len(c.invoices),
        'total_spent': _customer_total_spent(c),
    }


@app.route('/api/customers/<int:customer_id>', methods=['GET'])
def api_customer_profile(customer_id):
    session = get_session()
    try:
        c = session.query(Customer).filter(Customer.id == customer_id).first()
        if not c:
            return jsonify({'ok': False, 'error': 'مشتری یافت نشد.'}), 404

        data = _customer_full_dict(c)
        data['invoices'] = [{
            'id': inv.id,
            'invoice_number': inv.invoice_number,
            'total_amount': inv.total_amount,
            'status': inv.status.value,
            'payment_status': inv.payment_status.value,
            'created_at': inv.created_at.strftime('%Y-%m-%d %H:%M') if inv.created_at else None,
        } for inv in sorted(c.invoices, key=lambda i: i.created_at or datetime.min, reverse=True)]

        return jsonify({'ok': True, 'customer': data})
    finally:
        session.close()


@app.route('/api/customers/<int:customer_id>', methods=['PATCH'])
def api_customer_update(customer_id):
    data = request.get_json(silent=True) or {}
    if 'notes' not in data:
        return jsonify({'ok': False, 'error': 'فقط ویرایش یادداشت مجاز است.'}), 400

    session = get_session()
    try:
        c = session.query(Customer).filter(Customer.id == customer_id).first()
        if not c:
            return jsonify({'ok': False, 'error': 'مشتری یافت نشد.'}), 404
        c.notes = str(data['notes']).strip() or None
        session.commit()
        session.refresh(c)
        return jsonify({'ok': True, 'customer': _customer_full_dict(c)})
    except Exception as e:
        session.rollback()
        return jsonify({'ok': False, 'error': f'خطای سرور: {e}'}), 500
    finally:
        session.close()


@app.route('/api/customers/<int:customer_id>', methods=['DELETE'])
def api_customer_delete(customer_id):
    session = get_session()
    try:
        c = session.query(Customer).filter(Customer.id == customer_id).first()
        if not c:
            return jsonify({'ok': False, 'error': 'مشتری یافت نشد.'}), 404
        if len(c.invoices) > 0:
            return jsonify({'ok': False, 'error': 'این مشتری فاکتور ثبت‌شده دارد و قابل حذف نیست.'}), 400
        session.delete(c)
        session.commit()
        return jsonify({'ok': True})
    except Exception as e:
        session.rollback()
        return jsonify({'ok': False, 'error': f'خطای سرور: {e}'}), 500
    finally:
        session.close()
# ---------- Phase 5: Financial reports ----------

@app.route('/reports')
def reports_page():
    return render_template('reports.html', owner_ids=config.OWNER_IDS)


def _parse_report_range(date_from_str, date_to_str):
    if not date_from_str or not date_to_str:
        raise ValueError('بازه‌ی تاریخ ارسال نشده.')
    start_date = datetime.strptime(date_from_str, '%Y-%m-%d').replace(hour=0, minute=0, second=0, microsecond=0)
    end_date = datetime.strptime(date_to_str, '%Y-%m-%d').replace(hour=23, minute=59, second=59, microsecond=999999)
    if start_date > end_date:
        raise ValueError('تاریخ شروع نمی‌تواند بعد از تاریخ پایان باشد.')
    return start_date, end_date


@app.route('/api/reports', methods=['GET'])
def api_reports():
    report_type = request.args.get('type', 'revenue')
    date_from = request.args.get('date_from')
    date_to = request.args.get('date_to')

    try:
        start_date, end_date = _parse_report_range(date_from, date_to)
    except ValueError as e:
        return jsonify({'ok': False, 'error': str(e)}), 400

    session = get_session()
    try:
        base_query = session.query(Invoice).filter(
            Invoice.status == InvoiceStatus.final,
            Invoice.created_at >= start_date,
            Invoice.created_at <= end_date,
        )
        invoices = base_query.all()

        if report_type == 'revenue':
            daily_rev = {}
            curr = start_date
            while curr <= end_date:
                daily_rev[curr.date()] = 0
                curr += timedelta(days=1)
            for inv in invoices:
                daily_rev[inv.created_at.date()] += inv.total_amount

            sorted_dates = sorted(daily_rev.keys())
            labels = [d.strftime('%Y-%m-%d') for d in sorted_dates]
            values = [daily_rev[d] for d in sorted_dates]

            return jsonify({
                'ok': True,
                'type': 'revenue',
                'labels': labels,
                'values': values,
                'total': sum(values),
                'invoice_count': len(invoices),
            })

        elif report_type in ('top_products', 'worst_products'):
            items_query = session.query(
                InvoiceItem.product_name,
                func.sum(InvoiceItem.quantity).label('total_qty'),
            ).join(Invoice).filter(
                Invoice.status == InvoiceStatus.final,
                Invoice.created_at >= start_date,
                Invoice.created_at <= end_date,
            ).group_by(InvoiceItem.product_name).all()

            items_list = [(name, qty) for name, qty in items_query]
            items_list.sort(key=lambda x: x[1], reverse=(report_type == 'top_products'))
            items_list = items_list[:10]

            return jsonify({
                'ok': True,
                'type': report_type,
                'labels': [i[0] for i in items_list],
                'values': [i[1] for i in items_list],
            })

        elif report_type == 'discounts':
            total = sum(i.discount_value for i in invoices)
            return jsonify({'ok': True, 'type': 'discounts', 'total': total, 'invoice_count': len(invoices)})

        elif report_type == 'shipping':
            total = sum(i.shipping_cost for i in invoices)
            return jsonify({'ok': True, 'type': 'shipping', 'total': total, 'invoice_count': len(invoices)})

        else:
            return jsonify({'ok': False, 'error': 'نوع گزارش نامعتبر است.'}), 400
    finally:
        session.close()
# ---------- Phase 6: Settings ----------
UPLOAD_DIR = os.path.join(os.path.dirname(__file__), 'static', 'uploads')
os.makedirs(UPLOAD_DIR, exist_ok=True)
ALLOWED_LOGO_EXTENSIONS = {'png', 'jpg', 'jpeg', 'webp'}
FULL_ZIP_IGNORE_DIRS = {
    '.git', '__pycache__', 'venv', '.venv', 'env',
    'node_modules', '.idea', '.vscode', '.mypy_cache',
    '.pytest_cache', '.cache', '.tox',
}


def _get_setting(session, key, default=None):
    row = session.query(Setting).filter(Setting.key == key).first()
    return row.value if row and row.value is not None else default


def _set_setting(session, key, value):
    row = session.query(Setting).filter(Setting.key == key).first()
    if not row:
        row = Setting(key=key, value=value)
        session.add(row)
    else:
        row.value = value


@app.route('/settings')
def settings_page():
    return render_template('settings.html')


@app.route('/api/settings', methods=['GET'])
def api_settings_get():
    session = get_session()
    try:
        logo_rel_path = _get_setting(session, 'shop_logo_path')
        return jsonify({
            'ok': True,
            'shop_name': _get_setting(session, 'shop_name', ''),
            'shop_phone': _get_setting(session, 'shop_phone', ''),
            'invoice_prefix': _get_setting(session, 'invoice_prefix', 'INV-'),
            'logo_url': ('/static/' + logo_rel_path) if logo_rel_path else None,
        })
    finally:
        session.close()


@app.route('/api/settings', methods=['PATCH'])
def api_settings_update():
    data = request.get_json(silent=True) or {}
    allowed = {'shop_name', 'shop_phone', 'invoice_prefix'}
    updates = {k: str(v).strip() for k, v in data.items() if k in allowed}
    if not updates:
        return jsonify({'ok': False, 'error': 'هیچ فیلد معتبری برای ذخیره ارسال نشده.'}), 400

    session = get_session()
    try:
        for key, value in updates.items():
            _set_setting(session, key, value)
        session.commit()
        return jsonify({'ok': True})
    except Exception as e:
        session.rollback()
        return jsonify({'ok': False, 'error': f'خطای سرور: {e}'}), 500
    finally:
        session.close()


@app.route('/api/settings/logo', methods=['POST'])
def api_settings_logo_upload():
    file = request.files.get('logo')
    if not file or not file.filename:
        return jsonify({'ok': False, 'error': 'فایلی ارسال نشده.'}), 400

    ext = file.filename.rsplit('.', 1)[-1].lower() if '.' in file.filename else ''
    if ext not in ALLOWED_LOGO_EXTENSIONS:
        return jsonify({'ok': False, 'error': 'فرمت مجاز: png, jpg, jpeg, webp'}), 400

    filename = secure_filename(f'shop_logo.{ext}')
    save_path = os.path.join(UPLOAD_DIR, filename)

    for old_ext in ALLOWED_LOGO_EXTENSIONS:
        old_path = os.path.join(UPLOAD_DIR, f'shop_logo.{old_ext}')
        if os.path.exists(old_path):
            os.remove(old_path)

    file.save(save_path)
    rel_path = f'uploads/{filename}'

    session = get_session()
    try:
        _set_setting(session, 'shop_logo_path', rel_path)
        session.commit()
        return jsonify({'ok': True, 'logo_url': '/static/' + rel_path})
    except Exception as e:
        session.rollback()
        return jsonify({'ok': False, 'error': f'خطای سرور: {e}'}), 500
    finally:
        session.close()



# ---------- Phase 7: Instagram module (web panel) ----------

@app.route('/ig')
def ig_hub_page():
    return render_template('ig_hub.html')


@app.route('/ig/history')
def ig_history_page():
    return render_template('ig_history.html')


@app.route('/ig/scheduled')
def ig_scheduled_page():
    return render_template('ig_scheduled.html')


@app.route('/ig/profile')
def ig_profile_page():
    return render_template('ig_profile.html')


@app.route('/ig/insights')
def ig_insights_page():
    return render_template('ig_insights.html')


def _ig_entry_dict(e):
    return {
        'timestamp': e.get('timestamp'),
        'caption_preview': e.get('caption_preview'),
        'image_count': e.get('image_count'),
        'status': e.get('status'),
        'image_urls': e.get('image_urls') or [],
        'buffer_post_id': e.get('buffer_post_id'),
        'stats': e.get('stats'),
    }


@app.route('/api/ig/history', methods=['GET'])
def api_ig_history():
    try:
        limit = int(request.args.get('limit', 50))
    except (TypeError, ValueError):
        limit = 50
    # اگه chat_id مشخص شد، فقط اون رو برگردون؛ وگرنه همه‌ی کاربران
    chat_id_param = request.args.get('chat_id')
    if chat_id_param:
        try:
            cid = int(chat_id_param)
        except ValueError:
            cid = INSTAGRAM_CHAT_ID
        entries = post_history_store.get_history(cid, limit=limit)
    else:
        entries = post_history_store.get_all_history(limit=limit)
    return jsonify({'ok': True, 'entries': [_ig_entry_dict(e) for e in entries]})


@app.route('/api/ig/scheduled', methods=['GET'])
def api_ig_scheduled():
    # اگه chat_id مشخص شد، فقط اون رو برگردون؛ وگرنه همه‌ی کاربران
    chat_id_param = request.args.get('chat_id')
    if chat_id_param:
        try:
            cid = int(chat_id_param)
        except ValueError:
            cid = INSTAGRAM_CHAT_ID
        entries = post_history_store.get_scheduled(cid)
    else:
        entries = post_history_store.get_all_scheduled()
    return jsonify({'ok': True, 'entries': [_ig_entry_dict(e) for e in entries]})


@app.route('/api/ig/scheduled/<buffer_post_id>', methods=['DELETE'])
def api_ig_scheduled_delete(buffer_post_id):
    try:
        buffer_publisher.delete_post(buffer_post_id, BUFFER_API_KEY)
        removed_entry = post_history_store.remove_by_buffer_id(INSTAGRAM_CHAT_ID, buffer_post_id)
        if removed_entry and removed_entry.get('publitio_file_id'):
            publitio_host.cancel_pending(removed_entry['publitio_file_id'])
            threading.Thread(
                target=publitio_host.delete_now,
                args=(removed_entry['publitio_file_id'],),
                daemon=True,
            ).start()
        return jsonify({'ok': True})
    except Exception as e:
        return jsonify({'ok': False, 'error': f'خطا در حذف پست زمان‌بندی‌شده: {e}'}), 500


@app.route('/api/ig/profile', methods=['GET'])
def api_ig_profile_get():
    profile = shop_profile_store.get_profile(INSTAGRAM_CHAT_ID)
    return jsonify({'ok': True, 'profile': profile})


@app.route('/api/ig/profile', methods=['POST'])
def api_ig_profile_set():
    data = request.get_json(silent=True) or {}
    profile_text = str(data.get('profile', '')).strip()
    if not profile_text:
        return jsonify({'ok': False, 'error': 'متن زمینه‌ی فروشگاه نمی‌تواند خالی باشد.'}), 400
    shop_profile_store.set_profile(INSTAGRAM_CHAT_ID, profile_text)
    return jsonify({'ok': True, 'profile': profile_text})

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=config.WEBAPP_PORT)


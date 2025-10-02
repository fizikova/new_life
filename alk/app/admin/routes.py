from flask import render_template, request, redirect, url_for, flash, current_app
from flask_login import login_required, current_user
from sqlalchemy import text, func
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash
from decimal import Decimal, InvalidOperation
from openpyxl import load_workbook
import os, csv, json
from datetime import datetime

from ..models import (
    db, admin_required,
    User, Category, Product, Order, OrderItem,
    ImportJob, ExportJob
)
from . import bp

def _img_allowed(filename: str) -> bool:
    if not filename or "." not in filename:
        return False
    ext = filename.rsplit(".", 1)[-1].lower()
    return ext in current_app.config["ALLOWED_IMAGE_EXT"]


@bp.route("/orders")
@login_required
@admin_required
def orders_list():
    status = request.args.get("status")
    q = Order.query
    if status:
        q = q.filter_by(status=status)
    q = q.order_by(Order.created_at.desc())
    orders = q.limit(200).all()

    order_items_map = {}
    if orders:
        oids = [o.id for o in orders]
        pairs = (
            db.session.query(OrderItem, Product)
            .join(Product, Product.id == OrderItem.product_id)
            .filter(OrderItem.order_id.in_(oids))
            .all()
        )
        for oi, p in pairs:
            order_items_map.setdefault(oi.order_id, []).append((oi, p))

    return render_template("admin/orders.html",
                           orders=orders,
                           order_items_map=order_items_map,
                           status=status)

@bp.route("/orders/<int:oid>/set/<string:new_status>", methods=["POST"])
@login_required
@admin_required
def order_set_status(oid, new_status):
    allowed = {"pending", "paid", "shipped", "completed", "cancelled"}
    if new_status not in allowed:
        flash("Недопустимый статус", "danger")
        return redirect(url_for("admin.orders_list"))

    order = Order.query.get_or_404(oid)

    pairs = (
        db.session.query(OrderItem, Product)
        .join(Product, Product.id == OrderItem.product_id)
        .filter(OrderItem.order_id == order.id)
        .all()
    )

    if new_status == "completed":
        for oi, p in pairs:
            if p.status == "reserved":
                p.status = "sold"
    elif new_status == "cancelled":
        for oi, p in pairs:
            if p.status == "reserved":
                p.status = "available"

    order.status = new_status
    touched_pids = set()
    for oi, p in pairs:
        touched_pids.add(p.id)
    for pid in touched_pids:
        from ..products.routes import _recalc_popularity_rating
        _recalc_popularity_rating(pid)

    db.session.commit()
    flash(f"Заказ #{order.id}: статус изменён на {new_status}", "success")
    return redirect(url_for("admin.orders_list"))


@bp.route("/exports")
@login_required
@admin_required
def exports_page():
    jobs = ExportJob.query.order_by(ExportJob.created_at.desc()).limit(100).all()
    return render_template("admin/exports.html", jobs=jobs)

@bp.route("/exports/run", methods=["POST"])
@login_required
@admin_required
def exports_run():
    entity = request.form.get("entity")   
    fmt    = request.form.get("format")   
    if entity not in {"product","user","order","report"}:
        flash("Неизвестная сущность для экспорта", "danger")
        return redirect(url_for("admin.exports_page"))
    if fmt not in {"csv","xlsx","json"}:
        flash("Неизвестный формат экспорта", "danger")
        return redirect(url_for("admin.exports_page"))

    os.makedirs(current_app.config["EXPORT_FOLDER"], exist_ok=True)

    job = ExportJob(
        user_id=request.form.get("user_id") or 1, 
        entity_type=entity,
        format=fmt,
        parameters=None,
        status="running",
    )
    db.session.add(job)
    db.session.commit()

    try:
        fname = build_export_filename(entity, fmt)
        fpath = os.path.join(current_app.config["EXPORT_FOLDER"], fname)

        if entity == "product":
            rows = export_products()
        elif entity == "user":
            rows = export_users()
        elif entity == "order":
            rows = export_orders()
        else: 
            rows = export_reports_combined()

        if fmt == "csv":
            write_csv(fpath, rows)
        elif fmt == "json":
            write_json(fpath, rows)
        else:
            write_xlsx(fpath, rows)

        job.status = "done"
        job.file_path = f"exports/{fname}"
        db.session.commit()
        flash("Экспорт выполнен", "success")
    except Exception as e:
        db.session.rollback()
        job.status = "error"
        job.error_log = str(e)
        db.session.add(job)
        db.session.commit()
        flash(f"Ошибка экспорта: {e}", "danger")

    return redirect(url_for("admin.exports_page"))

def build_export_filename(entity, fmt):
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"{entity}_{ts}.{fmt}"

def export_products():
    rows = []
    products = (
        db.session.query(Product, User, Category)
        .outerjoin(User, User.id == Product.user_id)
        .outerjoin(Category, Category.id == Product.category_id)
        .order_by(Product.created_at.desc())
        .all()
    )
    rows.append(["id","seller_id","seller_name","title","description","price","category_id","category_name",
                 "item_condition","image_url","rating_avg","status","created_at"])
    for p, u, c in products:
        rows.append([
            p.id, p.user_id, (u.name if u else None), p.title, p.description, str(p.price),
            p.category_id, (c.name if c else None), p.item_condition, p.image_url,
            str(p.rating_avg), p.status, p.created_at
        ])
    return rows

def export_users():
    rows = [["id","name","email","role","status","created_at"]]
    for u in User.query.order_by(User.created_at.desc()).all():
        rows.append([u.id, u.name, u.email, u.role, u.status, u.created_at])
    return rows

def export_orders():
    # заголовок
    rows = [["order_id","user_id","status","total","created_at","item_product_id","item_title","item_price","item_qty"]]
    pairs = (
        db.session.query(Order, OrderItem, Product)
        .join(OrderItem, Order.id == OrderItem.order_id)
        .join(Product, Product.id == OrderItem.product_id)
        .order_by(Order.created_at.desc())
        .all()
    )
    for o, oi, p in pairs:
        rows.append([o.id, o.user_id, o.status, str(o.total), o.created_at, p.id, p.title, str(oi.price), oi.quantity])
    return rows

def export_reports_combined():
    rows = [["[orders_daily_summary] order_date","orders_count","total_revenue","avg_order_value"]]
    for r in db.session.execute(text("SELECT order_date, orders_count, total_revenue, avg_order_value FROM orders_daily_summary")):
        rows.append([r.order_date, r.orders_count, r.total_revenue, r.avg_order_value])
    rows.append([]) 
    rows.append(["[sales_by_category] category_id","category_name","items_sold","total_revenue"])
    for r in db.session.execute(text("SELECT category_id, category_name, items_sold, total_revenue FROM sales_by_category")):
        rows.append([r.category_id, r.category_name, r.items_sold, r.total_revenue])
    return rows

def write_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        for row in rows:
            writer.writerow(row)

def write_json(path, rows):
    if not rows:
        payload = []
    else:
        if rows and rows[0] and not str(rows[0][0]).startswith("["):
            headers = rows[0]
            payload = [dict(zip(headers, r)) for r in rows[1:]]
        else:
    
            payload = rows
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

def write_xlsx(path, rows):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "export"
    for r in rows:
        ws.append(r)
    wb.save(path)


@bp.route("/analytics")
@login_required
@admin_required
def analytics():
    date_from = request.args.get("from")
    date_to = request.args.get("to")

    params_daily = {}
    where_daily = []
    if date_from:
        where_daily.append("order_date >= :df")
        params_daily["df"] = date_from
    if date_to:
        where_daily.append("order_date <= :dt")
        params_daily["dt"] = date_to
    where_sql_daily = ("WHERE " + " AND ".join(where_daily)) if where_daily else ""

    daily_sql = f"""
        SELECT order_date, orders_count, total_revenue, avg_order_value
        FROM orders_daily_summary
        {where_sql_daily}
        ORDER BY order_date DESC
        LIMIT 365
    """
    daily = list(db.session.execute(text(daily_sql), params_daily))

    by_cat_q = (
        db.session.query(
            Category.id.label("category_id"),
            Category.name.label("category_name"),
            func.count(OrderItem.product_id).label("items_sold"),
            func.sum(OrderItem.price * OrderItem.quantity).label("total_revenue"),
        )
        .join(Product, Product.category_id == Category.id)
        .join(OrderItem, OrderItem.product_id == Product.id)
        .join(Order, Order.id == OrderItem.order_id)
    )
    if date_from:
        by_cat_q = by_cat_q.filter(func.date(Order.created_at) >= date_from)
    if date_to:
        by_cat_q = by_cat_q.filter(func.date(Order.created_at) <= date_to)

    by_cat = (
        by_cat_q
        .group_by(Category.id, Category.name)
        .order_by(func.sum(OrderItem.price * OrderItem.quantity).desc())
        .all()
    )

    return render_template("admin/analytics.html",
                           daily=daily, by_cat=by_cat,
                           date_from=date_from or "", date_to=date_to or "")


@bp.route("/imports")
@login_required
@admin_required
def imports_page():
    jobs = ImportJob.query.order_by(ImportJob.created_at.desc()).limit(100).all()
    return render_template("admin/imports.html", jobs=jobs)

ALLOWED_IMPORT_EXT = {"csv", "json", "xlsx"}

def _ext(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def _as_str(v):
    return (str(v).strip() if v is not None else "")

def _as_int(v, default=None):
    try:
        if v in (None, ""):
            return default
        return int(v)
    except Exception:
        return default

def _as_decimal(v, default=None):
    if v in (None, ""):
        return default
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError, TypeError):
        return default


@bp.route("/imports/run", methods=["POST"])
@login_required
@admin_required
def imports_run():
    entity = request.form.get("entity")   
    file = request.files.get("file")
    if entity not in {"product","user","order"}:
        flash("Неизвестная сущность для импорта", "danger")
        return redirect(url_for("admin.imports_page"))
    if not file or not file.filename:
        flash("Файл не выбран", "danger")
        return redirect(url_for("admin.imports_page"))

    ext = _ext(file.filename)
    if ext not in ALLOWED_IMPORT_EXT:
        flash(f"Поддерживаемые форматы: {', '.join(sorted(ALLOWED_IMPORT_EXT))}", "danger")
        return redirect(url_for("admin.imports_page"))

    os.makedirs(current_app.config["IMPORT_FOLDER"], exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    stored_name = f"{entity}_{ts}.{ext}"
    fpath = os.path.join(current_app.config["IMPORT_FOLDER"], secure_filename(stored_name))
    file.save(fpath)

    job = ImportJob(
        user_id=current_user.id,
        source=stored_name,
        entity_type=entity,
        status="running",
    )
    db.session.add(job)
    db.session.commit()

    try:
        inserted, updated = 0, 0
        if ext == "csv":
            inserted, updated = import_csv(entity, fpath)
        elif ext == "json":
            inserted, updated = import_json(entity, fpath)
        elif ext == "xlsx":
            inserted, updated = import_xlsx(entity, fpath)
        else:
            raise ValueError("Неподдерживаемый формат")

        job.status = "done"
        job.error_log = f"inserted={inserted}, updated={updated}"
        db.session.commit()
        flash(f"Импорт завершён: {inserted} добавлено, {updated} обновлено", "success")
    except Exception as e:
        db.session.rollback()
        job.status = "error"
        job.error_log = str(e)
        db.session.add(job)
        db.session.commit()
        flash(f"Ошибка импорта: {e}", "danger")

    return redirect(url_for("admin.imports_page"))

def import_csv(entity: str, path: str):
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
    return import_rows(entity, rows)

def import_json(entity: str, path: str):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict) and "rows" in data:
        rows = data["rows"]
    elif isinstance(data, list):
        rows = data
    else:
        raise ValueError("JSON должен быть массивом объектов или иметь ключ 'rows'")
    return import_rows(entity, rows)

def import_xlsx(entity: str, path: str):
    wb = load_workbook(path)
    ws = wb.active
    headers, rows = [], []
    for i, row in enumerate(ws.iter_rows(values_only=True), start=1):
        if i == 1:
            headers = [(_as_str(h)) for h in row]
            continue
        obj = {}
        for h, v in zip(headers, row):
            if h:
                obj[h] = v
        rows.append(obj)
    return import_rows(entity, rows)

def import_rows(entity: str, rows: list[dict]):
    if entity == "product":
        return import_products(rows)
    elif entity == "user":
        return import_users(rows)
    elif entity == "order":
        return import_orders(rows)
    else:
        raise ValueError("Неизвестная сущность")


def import_products(rows):
    inserted, updated = 0, 0
    for r in rows:
        title = _as_str(r.get("title"))
        price = _as_decimal(r.get("price"))
        cond = _as_str(r.get("item_condition")).lower()
        if not title or price is None or cond not in {"new","vintage"}:
            continue 

        seller_id = _as_int(r.get("seller_id"))
        if not seller_id:
            seller_email = _as_str(r.get("seller_email")).lower()
            if seller_email:
                seller = User.query.filter_by(email=seller_email).first()
                seller_id = seller.id if seller else None
        if not seller_id:
            raise ValueError(f"product '{title}': не указан seller_id/seller_email")

        cat_id = None
        cat_name = _as_str(r.get("category") or r.get("category_name"))
        if cat_name:
            cat = Category.query.filter(func.lower(Category.name) == cat_name.lower()).first()
            if not cat:
                cat = Category(name=cat_name)
                db.session.add(cat)
                db.session.flush()
            cat_id = cat.id

        status = _as_str(r.get("status") or "available").lower()
        if status not in {"available","reserved","sold"}:
            status = "available"

        pid = _as_int(r.get("id"))
        item = Product.query.get(pid) if pid else None

        if item:
            item.title = title
            item.price = price
            item.item_condition = cond
            item.description = (_as_str(r.get("description")) or None)
            item.category_id = cat_id
            item.image_url = (_as_str(r.get("image_url")) or None)
            item.status = status
            updated += 1
        else:
            db.session.add(Product(
                user_id=int(seller_id),
                title=title,
                description=(_as_str(r.get("description")) or None),
                price=price,
                category_id=cat_id,
                item_condition=cond,
                image_url=(_as_str(r.get("image_url")) or None),
                status=status,
            ))
            inserted += 1

    db.session.commit()
    return inserted, updated


def import_users(rows):
    inserted, updated = 0, 0
    for r in rows:
        email = _as_str(r.get("email")).lower()
        name = _as_str(r.get("name"))
        if not email or not name:
            continue

        role = _as_str(r.get("role") or "buyer").lower()
        status = _as_str(r.get("status") or "active").lower()
        if role not in {"buyer","admin"}: role = "buyer"
        if status not in {"active","banned"}: status = "active"

        pwd_hash = _as_str(r.get("password_hash"))
        if not pwd_hash:
            pwd = _as_str(r.get("password")) or "changeme123"
            pwd_hash = generate_password_hash(pwd)

        user = User.query.filter_by(email=email).first()
        if user:
            user.name = name
            user.role = role
            user.status = status
            updated += 1
        else:
            db.session.add(User(
                name=name, email=email, password_hash=pwd_hash, role=role, status=status
            ))
            inserted += 1

    db.session.commit()
    return inserted, updated


def import_orders(rows):
    inserted, updated = 0, 0
    groups = {}
    for r in rows:
        oid = _as_int(r.get("order_id"))
        user_id = _as_int(r.get("user_id"))
        if not user_id:
            user_email = _as_str(r.get("user_email")).lower()
            if user_email:
                u = User.query.filter_by(email=user_email).first()
                user_id = u.id if u else None
        if not user_id:
            raise ValueError("order row: отсутствует user_id/user_email")

        key = (oid, int(user_id))
        groups.setdefault(key, []).append(r)

    for (oid, uid), items in groups.items():
        status = _as_str(items[0].get("status") or "pending").lower()
        if status not in {"pending","paid","shipped","completed","cancelled"}:
            status = "pending"

        order = Order.query.get(int(oid)) if oid else None
        if order:
            order.status = status
            OrderItem.query.filter_by(order_id=order.id).delete()
            updated += 1
        else:
            order = Order(user_id=uid, name="Импортированный заказ", address="—", status=status, total=Decimal("0.00"))
            db.session.add(order)
            db.session.flush()
            inserted += 1

        total = Decimal("0.00")
        for r in items:
            pid = _as_int(r.get("product_id"))
            qty = max(1, _as_int(r.get("quantity"), 1))
            price = _as_decimal(r.get("price"), Decimal("0.00"))
            if not pid:
                continue
            db.session.add(OrderItem(order_id=order.id, product_id=pid, quantity=qty, price=price))
            total += price * qty
        order.total = total

    db.session.commit()
    return inserted, updated

@bp.route("/products")
@login_required
@admin_required
def products_list():
    q = (request.args.get("q") or "").strip()
    status = request.args.get("status")
    category_id = request.args.get("category", type=int)
    page = request.args.get("page", 1, type=int)
    per_page = 20

    query = Product.query.outerjoin(Category)
    if q:
        like = f"%{q.lower()}%"
        query = query.filter(
            func.lower(Product.title).like(like) |
            func.lower(Product.description).like(like)
        )
    if status in {"available","reserved","sold"}:
        query = query.filter(Product.status == status)
    if category_id:
        query = query.filter(Product.category_id == category_id)

    query = query.order_by(Product.created_at.desc())
    pagination = query.paginate(page=page, per_page=per_page, error_out=False)
    items = pagination.items
    categories = Category.query.order_by(Category.name.asc()).all()

    return render_template("admin/products.html",
                           items=items, pagination=pagination,
                           q=q, status=status, category_id=category_id, categories=categories)

@bp.route("/products/<int:pid>/delete", methods=["POST"])
@login_required
@admin_required
def admin_product_delete(pid):
    item = Product.query.get_or_404(pid)
    db.session.delete(item)
    db.session.commit()
    flash("Товар удалён", "info")
    return redirect(request.referrer or url_for("admin.products_list"))


@bp.route("/")
@login_required
@admin_required
def dashboard():
    totals = {
        "orders": db.session.query(func.count(Order.id)).scalar(),
        "products": db.session.query(func.count(Product.id)).scalar(),
        "users": db.session.query(func.count(User.id)).scalar(),
        "imports": db.session.query(func.count(ImportJob.id)).scalar(),
        "exports": db.session.query(func.count(ExportJob.id)).scalar(),
    }
    return render_template("admin/index.html", totals=totals)


@bp.route("/products/<int:pid>/edit", methods=["GET", "POST"])
@login_required
@admin_required
def admin_product_edit(pid):
    item = Product.query.get_or_404(pid)
    categories = Category.query.order_by(Category.name.asc()).all()

    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        description = (request.form.get("description") or "").strip() or None
        price_raw = request.form.get("price")
        cond = (request.form.get("item_condition") or "").strip().lower()
        cat_id = request.form.get("category_id")
        status = (request.form.get("status") or "").strip().lower()

        errors = []
        try:
            price = Decimal(str(price_raw))
        except Exception:
            errors.append("Цена указана неверно")
            price = None
        if not title:
            errors.append("Название обязательно")
        if cond not in {"new", "vintage"}:
            errors.append("Состояние: выберите new/vintage")
        if status not in {"available", "reserved", "sold"}:
            errors.append("Статус: выберите available/reserved/sold")

        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("admin/product_edit.html",
                                   item=item, categories=categories)

        item.title = title
        item.description = description
        item.price = price
        item.item_condition = cond
        item.category_id = int(cat_id) if cat_id and cat_id.isdigit() else None
        item.status = status

        db.session.commit()
        flash("Товар обновлён", "success")
        return redirect(url_for("admin.products_list"))

    return render_template("admin/product_edit.html",
                           item=item, categories=categories)

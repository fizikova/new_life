import os
import uuid
from urllib.parse import urlparse, urljoin

from flask import current_app, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename

from ..models import db, Product, Category
from . import bp
from .forms import ProductForm, EmptyForm
from ..models import db, Product, Category, CartItem, Order, OrderItem, favorites
from .forms import ProductForm, EmptyForm, AddToCartForm, CheckoutForm, OrderEditForm

from sqlalchemy.orm import joinedload




def _allowed(filename: str) -> bool:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return ext in current_app.config["ALLOWED_IMAGE_EXT"]


def _is_safe_url(target: str) -> bool:
    ref_url = urlparse(request.host_url)
    test_url = urlparse(urljoin(request.host_url, target))
    return test_url.scheme in ("http", "https") and ref_url.netloc == test_url.netloc


@bp.route("/catalog")
def catalog():
    q = request.args.get("q", "").strip()
    category_id = request.args.get("category", type=int)
    condition = request.args.get("cond")
    sort = request.args.get("sort", "date_new")
    page = request.args.get("page", 1, type=int)
    per_page = 12

    query = Product.query
    if q:
        like = f"%{q.lower()}%"
        query = query.filter(
            db.func.lower(Product.title).like(like)
            | db.func.lower(Product.description).like(like)
        )
    if category_id:
        query = query.filter(Product.category_id == category_id)
    if condition in {"new", "vintage"}:
        query = query.filter(Product.item_condition == condition)

    
    if sort == "price_asc":
        query = query.order_by(Product.price.asc())
    elif sort == "price_desc":
        query = query.order_by(Product.price.desc())
    elif sort == "popularity":
        fav_counts = (
            db.session.query(
                favorites.c.product_id.label("pid"),
                db.func.count(favorites.c.user_id).label("fav_cnt")
            )
            .group_by(favorites.c.product_id)
            .subquery()
        )
        sold_counts = (
            db.session.query(
                OrderItem.product_id.label("pid"),
                db.func.count(OrderItem.order_id).label("sold_cnt")
            )
            .group_by(OrderItem.product_id)
            .subquery()
        )

        query = (
            query
            .outerjoin(fav_counts, fav_counts.c.pid == Product.id)
            .outerjoin(sold_counts, sold_counts.c.pid == Product.id)
            .order_by(
                (db.func.coalesce(fav_counts.c.fav_cnt, 0) +
                 db.func.coalesce(sold_counts.c.sold_cnt, 0)).desc(),
                Product.created_at.desc()
            )
        )
    else:
        query = query.order_by(Product.created_at.desc())


    pagination = query.paginate(page=page, per_page=per_page, error_out=False)
    items = pagination.items
    categories = Category.query.order_by(Category.name.asc()).all()

    fav_ids = set()
    if current_user.is_authenticated and items:
        fav_ids = {pid for (pid,) in current_user.liked.with_entities(Product.id).all()}

    form = EmptyForm()
    return render_template(
        "products/catalog.html",
        items=items,
        pagination=pagination,
        q=q,
        sort=sort,
        category_id=category_id,
        condition=condition,
        categories=categories,
        fav_ids=fav_ids,
        fav_form=form,
    )

@bp.route("/product/<int:pid>")
def product_detail(pid):
    product = Product.query.get_or_404(pid)
    is_fav = False
    if current_user.is_authenticated:
        is_fav = current_user.liked.filter_by(id=product.id).first() is not None
    form = EmptyForm()
    return render_template("products/detail.html", item=product, is_fav=is_fav, fav_form=form)


@bp.route("/product/<int:pid>/favorite", methods=["POST"])
@login_required
def product_favorite_toggle(pid):
    form = EmptyForm()
    if not form.validate_on_submit():
        flash("Неверный запрос", "danger")
        return redirect(url_for("products.product_detail", pid=pid))

    item = Product.query.get_or_404(pid)
    already = current_user.liked.filter_by(id=item.id).first() is not None
    action = request.form.get("action", "toggle")

    message = None

    if action == "add" and not already:
        current_user.liked.append(item)
        message = "Добавлено в избранное"
    elif action == "remove" and already:
        current_user.liked.remove(item)
        message = "Удалено из избранного"
    elif action == "toggle":
        if already:
            current_user.liked.remove(item)
            message = "Удалено из избранного"
        else:
            current_user.liked.append(item)
            message = "Добавлено в избранное"

    
    db.session.flush()                
    _recalc_popularity_rating(item.id)
    db.session.commit()

    if message:
        flash(message, "success" if "Добавлено" in message else "info")

    nxt = form.next.data or request.referrer
    if nxt and _is_safe_url(nxt):
        return redirect(nxt)
    return redirect(url_for("products.product_detail", pid=pid))


@bp.route("/favorites")
@login_required
def favorites_page():
    page = request.args.get("page", 1, type=int)
    per_page = 12
    query = (
        Product.query.join(Product.liked_by)
        .filter_by(id=current_user.id)
        .order_by(Product.created_at.desc())
    )
    pagination = query.paginate(page=page, per_page=per_page, error_out=False)
    items = pagination.items
    form = EmptyForm()
    fav_ids = {it.id for it in items}
    return render_template(
        "products/favorites.html",
        items=items,
        pagination=pagination,
        fav_form=form,
        fav_ids=fav_ids,
    )


@bp.route("/my/products")
@login_required
def my_products():
    items = (
        Product.query.filter_by(user_id=current_user.id)
        .order_by(Product.created_at.desc())
        .all()
    )
    return render_template("products/my_list.html", items=items)


@bp.route("/product/new", methods=["GET", "POST"])
@login_required
def product_new():
    form = ProductForm()
    form.category_id.choices = [(0, "— без категории —")] + [
        (c.id, c.name) for c in Category.query.order_by(Category.name)
    ]
    if form.validate_on_submit():
        image_url = None
        if form.image.data:
            file = form.image.data
            filename = secure_filename(file.filename or "")
            if not filename or not _allowed(filename):
                flash("Недопустимый формат изображения", "danger")
                return render_template("products/create_edit.html", form=form, mode="create")
            ext = filename.rsplit(".", 1)[-1].lower()
            fname = f"{uuid.uuid4().hex}.{ext}"
            upload_dir = current_app.config["UPLOAD_FOLDER"]
            os.makedirs(upload_dir, exist_ok=True)
            path = os.path.join(upload_dir, fname)
            file.save(path)
            image_url = f"uploads/{fname}"

        category_val = form.category_id.data if form.category_id.data != 0 else None
        item = Product(
            user_id=current_user.id,
            title=form.title.data.strip(),
            description=form.description.data.strip() if form.description.data else None,
            price=form.price.data,
            category_id=category_val,
            item_condition=form.item_condition.data,
            image_url=image_url,
        )
        db.session.add(item)
        db.session.commit()
        flash("Товар создан", "success")
        return redirect(url_for("products.my_products"))
    return render_template("products/create_edit.html", form=form, mode="create")


@bp.route("/product/<int:pid>/edit", methods=["GET", "POST"])
@login_required
def product_edit(pid):
    item = Product.query.get_or_404(pid)
    if item.user_id != current_user.id and current_user.role != "admin":
        flash("Нет доступа", "danger")
        return redirect(url_for("products.my_products"))

    form = ProductForm(obj=item)
    form.category_id.choices = [(0, "— без категории —")] + [
        (c.id, c.name) for c in Category.query.order_by(Category.name)
    ]
    form.category_id.data = item.category_id or 0

    if form.validate_on_submit():
        item.title = form.title.data.strip()
        item.description = form.description.data.strip() if form.description.data else None
        item.price = form.price.data
        item.category_id = form.category_id.data or None
        item.item_condition = form.item_condition.data

        if form.image.data:
            file = form.image.data
            filename = secure_filename(file.filename or "")
            if filename and _allowed(filename):
                ext = filename.rsplit(".", 1)[-1].lower()
                fname = f"{uuid.uuid4().hex}.{ext}"
                upload_dir = current_app.config["UPLOAD_FOLDER"]
                os.makedirs(upload_dir, exist_ok=True)
                path = os.path.join(upload_dir, fname)
                file.save(path)
                item.image_url = f"uploads/{fname}"
            else:
                flash("Недопустимый формат изображения", "danger")
                return render_template("products/create_edit.html", form=form, mode="edit", item=item)

        db.session.commit()
        flash("Изменения сохранены", "success")
        return redirect(url_for("products.my_products"))

    return render_template("products/create_edit.html", form=form, mode="edit", item=item)


@bp.route("/product/<int:pid>/delete", methods=["POST"])
@login_required
def product_delete(pid):
    item = Product.query.get_or_404(pid)
    if item.user_id != current_user.id and current_user.role != "admin":
        flash("Нет доступа", "danger")
        return redirect(url_for("products.my_products"))
    db.session.delete(item)
    db.session.commit()
    flash("Товар удалён", "info")
    return redirect(url_for("products.my_products"))


@bp.route("/cart/add/<int:pid>", methods=["POST"])
@login_required
def cart_add(pid):
    form = AddToCartForm()
    if not form.validate_on_submit():
        flash("Неверные данные", "danger")
        return redirect(request.referrer or url_for("products.catalog"))

    product = Product.query.get_or_404(pid)
    if product.status != "available":
        flash("Товар недоступен для покупки", "warning")
        return redirect(request.referrer or url_for("products.product_detail", pid=pid))
    if product.user_id == current_user.id:
        flash("Нельзя добавлять в корзину свой товар", "warning")
        return redirect(request.referrer or url_for("products.product_detail", pid=pid))

    item = CartItem.query.filter_by(user_id=current_user.id, product_id=pid).first()
    qty = int(form.quantity.data or 1)
    if item:
        item.quantity = min(item.quantity + qty, 999)
    else:
        item = CartItem(user_id=current_user.id, product_id=pid, quantity=min(qty, 999))
        db.session.add(item)
    db.session.commit()
    flash("Товар добавлен в корзину", "success")

    nxt = form.next.data or request.referrer
    return redirect(nxt or url_for("products.cart_page"))


@bp.route("/cart")
@login_required
def cart_page():
    items = (
        CartItem.query
        .options(joinedload(CartItem.product))  
        .filter_by(user_id=current_user.id)
        .all()
    )
    form = CheckoutForm()
    return render_template("products/cart.html", items=items, form=form)


@bp.route("/cart/remove/<int:pid>", methods=["POST"])
@login_required
def cart_remove(pid):
    item = CartItem.query.filter_by(user_id=current_user.id, product_id=pid).first()
    if item:
        db.session.delete(item)
        db.session.commit()
        flash("Позиция удалена из корзины", "info")
    return redirect(url_for("products.cart_page"))


@bp.route("/cart/clear", methods=["POST"])
@login_required
def cart_clear():
    CartItem.query.filter_by(user_id=current_user.id).delete()
    db.session.commit()
    flash("Корзина очищена", "info")
    return redirect(url_for("products.cart_page"))


@bp.route("/checkout", methods=["GET", "POST"])
@login_required
def checkout():
    items = (
        db.session.query(CartItem, Product)
        .join(Product, Product.id == CartItem.product_id)
        .filter(CartItem.user_id == current_user.id)
        .all()
    )
    if not items:
        flash("Корзина пуста", "warning")
        return redirect(url_for("products.cart_page"))

    form = CheckoutForm()

    if form.validate_on_submit():
        order_items = []
        total = 0.0
        for ci, p in items:
            if p.status != "available":
                continue
            qty = max(1, int(ci.quantity))
            price = float(p.price)
            total += price * qty
            order_items.append((p, qty, price))

        if not order_items:
            flash("Ни один товар в корзине не доступен для оформления (уже зарезервирован/продан).", "danger")
            return redirect(url_for("products.cart_page"))

        order = Order(
            user_id=current_user.id,
            name=form.name.data.strip(),
            address=form.address.data.strip(),
            phone=(form.phone.data or "").strip() or None,
            email=(form.email.data or "").strip() or None,
            comment=(form.comment.data or "").strip() or None,
            total=total,
            status="pending",
        )
        db.session.add(order)
        db.session.flush()  

        for p, qty, price in order_items:
            db.session.add(OrderItem(order_id=order.id, product_id=p.id, quantity=qty, price=price))
            p.status = "reserved"

        CartItem.query.filter_by(user_id=current_user.id).delete()
        db.session.commit()

        flash("Заказ оформлен. Товары зарезервированы.", "success")
        return redirect(url_for("products.order_success", oid=order.id))

    return render_template("products/checkout.html", form=form, items=items)


@bp.route("/order/<int:oid>/success")
@login_required
def order_success(oid):
    order = Order.query.filter_by(id=oid, user_id=current_user.id).first_or_404()
    return render_template("products/order_success.html", order=order)


@bp.route("/account/orders")
@login_required
def account_orders():
    page = request.args.get("page", 1, type=int)
    per_page = 10
    q = Order.query.filter_by(user_id=current_user.id).order_by(Order.created_at.desc())
    pagination = q.paginate(page=page, per_page=per_page, error_out=False)
    items = pagination.items

    order_items = {}
    if items:
        ids = [o.id for o in items]
        pairs = (
            db.session.query(OrderItem, Product)
            .join(Product, Product.id == OrderItem.product_id)
            .filter(OrderItem.order_id.in_(ids))
            .all()
        )
        for oi, p in pairs:
            order_items.setdefault(oi.order_id, []).append((oi, p))

    product_form = ProductForm()
    product_form.category_id.choices = [(0, "— без категории —")] + [
        (c.id, c.name) for c in Category.query.order_by(Category.name)
    ]

    return render_template(
        "account/orders.html",
        orders=items,
        pagination=pagination,
        order_items=order_items,
        product_form=product_form,
    )

@bp.route("/account/orders/<int:oid>")
@login_required
def account_order_detail(oid):
    order = Order.query.filter_by(id=oid, user_id=current_user.id).first_or_404()
    pairs = (
        db.session.query(OrderItem, Product)
        .join(Product, Product.id == OrderItem.product_id)
        .filter(OrderItem.order_id == order.id)
        .all()
    )
    return render_template("account/order_detail.html", order=order, pairs=pairs)

@bp.route("/account/orders/<int:oid>/edit", methods=["GET","POST"])
@login_required
def account_order_edit(oid):
    order = Order.query.filter_by(id=oid, user_id=current_user.id).first_or_404()
    if order.status not in {"pending","paid"}:
        flash("Редактирование недоступно для этого статуса", "warning")
        return redirect(url_for("products.account_order_detail", oid=oid))
    form = OrderEditForm(obj=order)
    if form.validate_on_submit():
        order.name = form.name.data.strip()
        order.address = form.address.data.strip()
        order.phone = form.phone.data.strip() if form.phone.data else None
        order.email = form.email.data.strip() if form.email.data else None
        order.comment = form.comment.data.strip() if form.comment.data else None
        db.session.commit()
        flash("Данные заказа обновлены", "success")
        return redirect(url_for("products.account_order_detail", oid=oid))
    return render_template("account/order_edit.html", form=form, order=order)

@bp.route("/account/orders/<int:oid>/cancel", methods=["POST"])
@login_required
def account_order_cancel(oid):
    order = Order.query.filter_by(id=oid, user_id=current_user.id).first_or_404()
    if order.status in {"completed","cancelled"}:
        flash("Заказ уже завершён или отменён", "info")
        return redirect(url_for("products.account_order_detail", oid=oid))

    pairs = (
        db.session.query(OrderItem, Product)
        .join(Product, Product.id == OrderItem.product_id)
        .filter(OrderItem.order_id == order.id)
        .all()
    )
    for oi, p in pairs:
        if p.status == "reserved":
            p.status = "available"

    order.status = "cancelled"
    db.session.commit()
    flash("Заказ отменён", "success")
    return redirect(url_for("products.account_orders"))


def _recalc_popularity_rating(product_id: int):
    fav_count = (
        db.session.query(db.func.count())
        .select_from(favorites)
        .filter(favorites.c.product_id == product_id)
        .scalar()
    ) or 0

    sold_count = (
        db.session.query(db.func.count())
        .select_from(OrderItem)
        .filter(OrderItem.product_id == product_id)
        .scalar()
    ) or 0

    score = fav_count * 1 + sold_count * 2
    rating = min(5.0, round(score / 2.0, 1))

    p = Product.query.get(product_id)
    if p:
        p.rating_avg = rating
        db.session.add(p)

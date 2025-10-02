from datetime import datetime
from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin, LoginManager
from sqlalchemy import CheckConstraint, func
from functools import wraps
from flask import abort
from flask_login import current_user


db = SQLAlchemy()
login_manager = LoginManager()

# Ассоциации
favorites = db.Table(
    "favorites",
    db.Column("user_id", db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    db.Column("product_id", db.Integer, db.ForeignKey("products.id", ondelete="CASCADE"), primary_key=True),
    db.Column("created_at", db.DateTime, server_default=func.now())
)

class User(UserMixin, db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(100), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(10), nullable=False, default="buyer")   # buyer|admin
    status = db.Column(db.String(10), nullable=False, default="active") # active|banned
    created_at = db.Column(db.DateTime, server_default=func.now(), nullable=False)

    products = db.relationship("Product", backref="seller", lazy=True, cascade="all,delete")
    cart_items = db.relationship("CartItem", backref="user", lazy=True, cascade="all,delete")
    orders = db.relationship("Order", backref="buyer", lazy=True, cascade="all,delete")
    liked = db.relationship("Product", secondary=favorites, backref="liked_by", lazy="dynamic")

    __table_args__ = (
        CheckConstraint("role in ('buyer','admin')", name="ck_users_role"),
        CheckConstraint("status in ('active','banned')", name="ck_users_status"),
    )

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

class Category(db.Model):
    __tablename__ = "categories"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False, unique=True)

class Product(db.Model):
    __tablename__ = "products"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text)
    price = db.Column(db.Numeric(10,2), nullable=False)
    category_id = db.Column(db.Integer, db.ForeignKey("categories.id", ondelete="SET NULL"))
    item_condition = db.Column(db.String(10), nullable=False)  # new|vintage
    image_url = db.Column(db.String(255))
    rating_avg = db.Column(db.Numeric(2,1), nullable=False, server_default="0.0")
    status = db.Column(db.String(10), nullable=False, server_default="available")  # available|reserved|sold
    created_at = db.Column(db.DateTime, server_default=func.now(), nullable=False)

    category = db.relationship("Category", backref="products")

    __table_args__ = (
        CheckConstraint("item_condition in ('new','vintage')", name="ck_products_condition"),
        CheckConstraint("status in ('available','reserved','sold')", name="ck_products_status"),
    )

class CartItem(db.Model):
    __tablename__ = "cart_items"
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id", ondelete="CASCADE"), primary_key=True)
    quantity = db.Column(db.Integer, nullable=False, default=1)
    product = db.relationship("Product")

class Order(db.Model):
    __tablename__ = "orders"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(100), nullable=False)
    address = db.Column(db.Text, nullable=False)
    phone = db.Column(db.String(20))
    email = db.Column(db.String(100))
    comment = db.Column(db.Text)
    total = db.Column(db.Numeric(10,2), nullable=False, server_default="0.00")
    status = db.Column(db.String(15), nullable=False, server_default="pending")  # pending|paid|shipped|completed|cancelled
    created_at = db.Column(db.DateTime, server_default=func.now(), nullable=False)

    items = db.relationship("OrderItem", backref="order", cascade="all,delete")

    __table_args__ = (
        CheckConstraint("status in ('pending','paid','shipped','completed','cancelled')", name="ck_orders_status"),
    )

class OrderItem(db.Model):
    __tablename__ = "order_items"
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id", ondelete="CASCADE"), primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), primary_key=True)
    quantity = db.Column(db.Integer, nullable=False, default=1)
    price = db.Column(db.Numeric(10,2), nullable=False)
    product = db.relationship("Product")

class ImportJob(db.Model):
    __tablename__ = "import_jobs"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    source = db.Column(db.String(255), nullable=False)
    entity_type = db.Column(db.String(10), nullable=False) # product|user|order
    status = db.Column(db.String(10), nullable=False, server_default="pending") # pending|running|done|error
    created_at = db.Column(db.DateTime, server_default=func.now(), nullable=False)
    started_at = db.Column(db.DateTime)
    finished_at = db.Column(db.DateTime)
    error_log = db.Column(db.Text)

    __table_args__ = (
        CheckConstraint("entity_type in ('product','user','order')", name="ck_import_entity"),
        CheckConstraint("status in ('pending','running','done','error')", name="ck_import_status"),
    )

class ExportJob(db.Model):
    __tablename__ = "export_jobs"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    entity_type = db.Column(db.String(10), nullable=False) # product|user|order|report
    format = db.Column(db.String(10), nullable=False, server_default="csv") # csv|xlsx|json
    parameters = db.Column(db.Text)  # храним JSON-строкой
    status = db.Column(db.String(10), nullable=False, server_default="pending")
    created_at = db.Column(db.DateTime, server_default=func.now(), nullable=False)
    started_at = db.Column(db.DateTime)
    finished_at = db.Column(db.DateTime)
    file_path = db.Column(db.String(255))
    error_log = db.Column(db.Text)

    __table_args__ = (
        CheckConstraint("entity_type in ('product','user','order','report')", name="ck_export_entity"),
        CheckConstraint("format in ('csv','xlsx','json')", name="ck_export_format"),
        CheckConstraint("status in ('pending','running','done','error')", name="ck_export_status"),
    )

def admin_required(f):
    @wraps(f)
    def _wrap(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role != "admin":
            abort(403)
        return f(*args, **kwargs)
    return _wrap

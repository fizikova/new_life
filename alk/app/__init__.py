from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_login import LoginManager
from .models import db, login_manager

def create_app():
    app = Flask(__name__, instance_relative_config=False,
            static_folder="static", static_url_path="/static")
    app.config.from_object("config.Config")

    db.init_app(app)
    Migrate(app, db)

    login_manager.init_app(app)
    login_manager.login_view = "auth.login"

    # Blueprints
    from .auth.routes import bp as auth_bp
    from .main.routes import bp as main_bp
    from .products.routes import bp as products_bp
    from .admin import bp as admin_bp

    app.register_blueprint(auth_bp, url_prefix="/auth")
    app.register_blueprint(main_bp)
    app.register_blueprint(products_bp)
    app.register_blueprint(admin_bp, url_prefix="/admin")

    # CLI-команда для первичного наполнения
    @app.cli.command("seed")
    def seed():
        from .models import Category, db
        if not Category.query.first():
            for name in ["Все", "Винтаж", "Только новое", "Аксессуары", "Обувь"]:
                db.session.add(Category(name=name))
            db.session.commit()
            print("Seed: категории созданы")
        else:
            print("Seed: уже есть данные")

    @app.cli.command("create-views")
    def create_views():
        """Создаёт SQLite VIEW для аналитики, если их ещё нет."""
        from sqlalchemy import text
        from .models import db
        # удалять ничего не будем — просто IF NOT EXISTS
        db.session.execute(text("""
            CREATE VIEW IF NOT EXISTS orders_daily_summary AS
            SELECT
                DATE(o.created_at) AS order_date,
                COUNT(o.id)        AS orders_count,
                SUM(o.total)       AS total_revenue,
                AVG(o.total)       AS avg_order_value
            FROM orders o
            GROUP BY DATE(o.created_at);
        """))
        db.session.execute(text("""
            CREATE VIEW IF NOT EXISTS sales_by_category AS
            SELECT
                c.id                                 AS category_id,
                c.name                               AS category_name,
                COUNT(oi.product_id)                 AS items_sold,
                SUM(oi.price * oi.quantity)          AS total_revenue
            FROM order_items oi
            JOIN products p ON oi.product_id = p.id
            JOIN categories c ON p.category_id = c.id
            GROUP BY c.id, c.name;
        """))
        db.session.commit()
        print("VIEW созданы/уже существовали: orders_daily_summary, sales_by_category")


    return app

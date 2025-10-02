from flask import render_template
from flask_login import current_user
from . import bp

@bp.route("/")
def index():
    return render_template("index.html", user=current_user if not current_user.is_anonymous else None)

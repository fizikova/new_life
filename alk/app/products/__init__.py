from flask import Blueprint
bp = Blueprint("products", __name__, template_folder="../templates/products")
from . import routes

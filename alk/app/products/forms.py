from flask_wtf import FlaskForm
from wtforms import (
    StringField,
    TextAreaField,
    DecimalField,
    SelectField,
    SubmitField,
    FileField,
    HiddenField,
    IntegerField,
    PasswordField,
)
from wtforms.validators import (
    DataRequired,
    Email,          
    Length,
    NumberRange,
    Optional,
    EqualTo,
)

class ProductForm(FlaskForm):
    title = StringField("Название", validators=[DataRequired(), Length(max=255)])
    description = TextAreaField("Описание", validators=[Optional(), Length(max=5000)])
    price = DecimalField("Цена", places=2, rounding=None, validators=[DataRequired(), NumberRange(min=0)])
    category_id = SelectField("Категория", coerce=int, validators=[Optional()])
    item_condition = SelectField("Состояние", choices=[("new", "Новое"), ("vintage", "Винтаж")], validators=[DataRequired()])
    image = FileField("Фото (jpg/png/webp до 5МБ)", validators=[Optional()])
    submit = SubmitField("Сохранить")

class EmptyForm(FlaskForm):
    next = HiddenField()
    submit = SubmitField("OK")

class AddToCartForm(FlaskForm):
    quantity = IntegerField("Количество", default=1, validators=[DataRequired(), NumberRange(min=1, max=999)])
    next = HiddenField()
    submit = SubmitField("В корзину")

class CheckoutForm(FlaskForm):
    name = StringField("Имя", validators=[DataRequired(), Length(max=100)])
    address = TextAreaField("Адрес доставки", validators=[DataRequired()])
    phone = StringField("Телефон", validators=[Optional(), Length(max=20)])
    email = StringField("Email", validators=[Optional(), Email(), Length(max=100)])
    comment = TextAreaField("Комментарий", validators=[Optional(), Length(max=2000)])
    submit = SubmitField("Оформить заказ")

class OrderEditForm(FlaskForm):
    name = StringField("Имя", validators=[DataRequired(), Length(max=100)])
    address = TextAreaField("Адрес доставки", validators=[DataRequired()])
    phone = StringField("Телефон", validators=[Optional(), Length(max=20)])
    email = StringField("Email", validators=[Optional(), Email(), Length(max=100)])
    comment = TextAreaField("Комментарий", validators=[Optional(), Length(max=2000)])
    submit = SubmitField("Сохранить")

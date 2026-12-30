from datetime import datetime, date
import unicodedata

from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user

from app.extensions import db
from app.models import Expense, Employee, User, Seller
from app.models.expenses import CATEGORIAS_GASTO as CATEGORIAS, categorias_gasto_disponibles
from app.utils import role_required
from app.audit import registrar
from app.dinero import parsear_monto, como_float

expenses_bp = Blueprint("expenses", __name__, url_prefix="/gastos")

CATEGORIA_KEYS = [c[0] for c in CATEGORIAS]
METODOS = ["efectivo", "transferencia", "cheque", "otro"]


def _norm(texto):
    s = unicodedata.normalize("NFKD", str(texto or "").strip().lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(s.split())


def _categoria_limpia(texto):
    return " ".join(str(texto or "").split())[:100]


def _entero_o_none(valor):
    valor = str(valor or "").strip()
    return int(valor) if valor.isdigit() else None


def _datos_form():
    """Lee y valida los campos del formulario. Devuelve (datos, error)."""
    try:
        expense_date = datetime.strptime(request.form.get("expense_date", ""), "%Y-%m-%d").date()
    except (ValueError, TypeError):
        expense_date = date.today()

    categoria_raw = (request.form.get("category") or "otros").strip()
    if categoria_raw == "__otra__":
        category = _categoria_limpia(request.form.get("custom_category"))
        if not category:
            return None, "Escribe manualmente la categoría o en qué se gastó."
    else:
        category = _categoria_limpia(categoria_raw) or "otros"

    monto = parsear_monto(request.form.get("amount"))
    amount = como_float(monto) if monto is not None else 0
    if amount <= 0:
        return None, "El monto del gasto debe ser mayor a cero."

    payment_method = request.form.get("payment_method", "efectivo")
    if payment_method not in METODOS:
        payment_method = "efectivo"

    employee_id = _entero_o_none(request.form.get("employee_id"))
    if category != "sueldos" or not employee_id:
        employee_id = None
    elif not db.session.get(Employee, employee_id):
        employee_id = None

    caja_user_id = _entero_o_none(request.form.get("caja_user_id"))
    if payment_method != "efectivo" or not caja_user_id:
        caja_user_id = None  # solo los gastos en efectivo salen de una caja
    elif not db.session.get(User, caja_user_id):
        caja_user_id = None

    seller_id = _entero_o_none(request.form.get("seller_id"))
    if seller_id and not db.session.get(Seller, seller_id):
        seller_id = None

    return {
        "expense_date": expense_date,
        "category": category,
        "description": request.form.get("description", "").strip() or None,
        "amount": amount,
        "employee_id": employee_id,
        "caja_user_id": caja_user_id,
        "seller_id": seller_id,
        "payment_method": payment_method,
    }, None


def _contexto_form(expense=None, form_data=None):
    """Datos para el formulario de gasto (nuevo o editar), conservando categorias manuales."""
    employees = Employee.query.filter_by(active=True).order_by(Employee.name).all()
    usuarios = User.query.filter_by(active=True).order_by(User.full_name).all()
    vendedores = Seller.query.filter_by(active=True).order_by(Seller.name).all()
    categorias = list(categorias_gasto_disponibles())

    actual = None
    if form_data is not None:
        actual = (form_data.get("category") or "").strip()
    elif expense is not None:
        actual = expense.category
    else:
        actual = (request.args.get("category") or "").strip()

    if actual and actual != "__otra__":
        claves = {k for k, _ in categorias}
        if actual not in claves:
            categorias.append((actual, actual))

    pre_emp = request.args.get("employee_id", "")
    pre_caja = ""
    pre_seller = ""
    if expense is not None:
        pre_caja = expense.caja_user_id or ""
        pre_seller = expense.seller_id or ""
    elif form_data is None:
        pre_caja = request.args.get("caja_user_id", "")
        if not pre_caja and not current_user.is_admin():
            pre_caja = current_user.user_id
        pre_seller = _entero_o_none(request.args.get("seller_id")) or ""
        objetivo = "Administrador" if current_user.is_admin() else current_user.full_name
        if not pre_seller:
            for v in vendedores:
                if _norm(v.name) == _norm(objetivo):
                    pre_seller = v.seller_id
                    break

    return {
        "employees": employees,
        "usuarios": usuarios,
        "vendedores": vendedores,
        "categorias": categorias,
        "metodos": METODOS,
        "today": date.today().isoformat(),
        "pre_emp": pre_emp,
        "pre_cat": actual or "",
        "pre_caja": pre_caja,
        "pre_seller": pre_seller,
    }


@expenses_bp.route("/")
@login_required
@role_required("administrador")
def expenses_list():
    desde = request.args.get("desde", "").strip()
    hasta = request.args.get("hasta", "").strip()
    categoria = request.args.get("categoria", "").strip()
    caja_user_id = _entero_o_none(request.args.get("caja_user_id"))
    seller_id = _entero_o_none(request.args.get("seller_id"))

    query = Expense.query
    if categoria:
        query = query.filter(Expense.category == categoria)
    if caja_user_id:
        query = query.filter(Expense.caja_user_id == caja_user_id)
    if seller_id:
        query = query.filter(Expense.seller_id == seller_id)
    if desde:
        try:
            query = query.filter(Expense.expense_date >= datetime.strptime(desde, "%Y-%m-%d").date())
        except ValueError:
            pass
    if hasta:
        try:
            query = query.filter(Expense.expense_date <= datetime.strptime(hasta, "%Y-%m-%d").date())
        except ValueError:
            pass

    gastos = query.order_by(Expense.expense_date.desc(), Expense.expense_id.desc()).all()
    total = sum(float(g.amount) for g in gastos)
    usuarios = User.query.order_by(User.full_name).all()
    vendedores = Seller.query.order_by(Seller.name).all()

    return render_template("expenses_list.html", gastos=gastos, total=total,
                           categorias=categorias_gasto_disponibles(),
                           usuarios=usuarios, vendedores=vendedores,
                           desde=desde, hasta=hasta,
                           selected_categoria=categoria,
                           selected_caja=str(caja_user_id or ""),
                           selected_seller=str(seller_id or ""))


@expenses_bp.route("/nuevo", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def expense_new():
    if request.method == "POST":
        datos, error = _datos_form()
        if error:
            flash(error, "danger")
            return render_template("expense_form.html", expense=None, form_data=request.form,
                                   **_contexto_form(form_data=request.form))

        gasto = Expense(created_by=current_user.user_id, **datos)
        db.session.add(gasto)
        db.session.commit()
        flash(f"Gasto de ${datos['amount']:.2f} registrado.", "success")
        registrar("gasto_creado", detalle=f"Gasto {datos['category']} ${datos['amount']:.2f}", entidad="gasto", entidad_id=gasto.expense_id)
        return redirect(url_for("expenses.expenses_list"))

    return render_template("expense_form.html", expense=None, **_contexto_form())


@expenses_bp.route("/<int:expense_id>/editar", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def expense_edit(expense_id):
    gasto = Expense.query.get_or_404(expense_id)

    if request.method == "POST":
        datos, error = _datos_form()
        if error:
            flash(error, "danger")
            return render_template("expense_form.html", expense=gasto, form_data=request.form,
                                   **_contexto_form(expense=gasto, form_data=request.form))

        for campo, valor in datos.items():
            setattr(gasto, campo, valor)
        db.session.commit()
        flash("Gasto actualizado.", "success")
        return redirect(url_for("expenses.expenses_list"))

    return render_template("expense_form.html", expense=gasto, **_contexto_form(expense=gasto))


@expenses_bp.route("/<int:expense_id>/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def expense_delete(expense_id):
    gasto = Expense.query.get_or_404(expense_id)
    monto = float(gasto.amount)
    db.session.delete(gasto)
    db.session.commit()
    flash(f"Gasto de ${monto:.2f} eliminado.", "info")
    registrar("gasto_eliminado", detalle=f"Gasto de ${monto:.2f} eliminado", entidad="gasto", entidad_id=expense_id)
    return redirect(url_for("expenses.expenses_list"))

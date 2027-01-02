from datetime import datetime

from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required

from app.extensions import db
from app.models import Employee, EmployeeFingerprint
from app.utils import role_required

employees_bp = Blueprint("employees", __name__, url_prefix="/personal")

ROLES = [("vendedor", "Vendedor"), ("chofer", "Chofer"),
         ("administrador", "Administrador"), ("bodeguero", "Bodeguero"),
         ("mecanico", "Mecánico"), ("otro", "Otro")]

DIAS = [("1", "Lun"), ("2", "Mar"), ("3", "Mié"), ("4", "Jue"),
        ("5", "Vie"), ("6", "Sáb"), ("7", "Dom")]


def _parse_time(valor):
    valor = (valor or "").strip()
    if not valor:
        return None
    try:
        return datetime.strptime(valor, "%H:%M").time()
    except ValueError:
        return None


def _entero(valor, defecto):
    try:
        return int(valor)
    except (TypeError, ValueError):
        return defecto


def _horario_formulario():
    inicio = _parse_time(request.form.get("work_start"))
    fin = _parse_time(request.form.get("work_end"))
    lunch = max(0, min(180, _entero(request.form.get("lunch_minutes"), 60)))
    tolerancia = max(0, min(120, _entero(request.form.get("tolerance_minutes"), 10)))
    dias = []
    for dia in request.form.getlist("work_days"):
        if dia.isdigit() and 1 <= int(dia) <= 7 and dia not in dias:
            dias.append(dia)
    return {
        "work_start": inicio,
        "work_end": fin,
        "lunch_minutes": lunch,
        "tolerance_minutes": tolerancia,
        "work_days": ",".join(sorted(dias, key=int)) or "1,2,3,4,5",
    }


def _pin_valido(pin):
    return bool(pin) and pin.isdigit() and 4 <= len(pin) <= 6



@employees_bp.route("/")
@login_required
@role_required("administrador")
def employees_list():
    q = request.args.get("q", "").strip()
    query = Employee.query
    if q:
        query = query.filter(Employee.name.ilike(f"%{q}%"))
    employees = query.order_by(Employee.name).all()
    return render_template("employees_list.html", employees=employees, q=q)


@employees_bp.route("/nuevo", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def employee_new():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name:
            flash("El nombre es obligatorio.", "danger")
            return render_template("employee_form.html", employee=None, roles=ROLES, dias=DIAS)

        role = request.form.get("role", "vendedor")
        if role not in [r[0] for r in ROLES]:
            role = "otro"

        horario = _horario_formulario()
        if bool(horario["work_start"]) != bool(horario["work_end"]):
            flash("Debes indicar la hora de entrada y la hora de salida, o dejar ambas vacías.", "danger")
            return render_template("employee_form.html", employee=None, roles=ROLES, dias=DIAS)

        pin = request.form.get("pin", "").strip()
        if pin and not _pin_valido(pin):
            flash("El PIN debe tener entre 4 y 6 dígitos.", "danger")
            return render_template("employee_form.html", employee=None, roles=ROLES, dias=DIAS)

        empleado = Employee(
            name=name,
            role=role,
            phone=request.form.get("phone", "").strip() or None,
            base_salary=float(request.form.get("base_salary") or 0),
            active=True,
            **horario,
        )
        if pin:
            empleado.set_pin(pin)
        db.session.add(empleado)
        db.session.commit()
        flash(f"'{name}' agregado al personal.", "success")
        return redirect(url_for("employees.employees_list"))

    return render_template("employee_form.html", employee=None, roles=ROLES, dias=DIAS)


@employees_bp.route("/<int:employee_id>/editar", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def employee_edit(employee_id):
    employee = Employee.query.get_or_404(employee_id)

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name:
            flash("El nombre es obligatorio.", "danger")
            return render_template("employee_form.html", employee=employee, roles=ROLES, dias=DIAS)

        role = request.form.get("role", employee.role)
        if role not in [r[0] for r in ROLES]:
            role = employee.role

        horario = _horario_formulario()
        if bool(horario["work_start"]) != bool(horario["work_end"]):
            flash("Debes indicar la hora de entrada y la hora de salida, o dejar ambas vacías.", "danger")
            return render_template("employee_form.html", employee=employee, roles=ROLES, dias=DIAS)

        pin = request.form.get("pin", "").strip()
        if pin and not _pin_valido(pin):
            flash("El PIN debe tener entre 4 y 6 dígitos.", "danger")
            return render_template("employee_form.html", employee=employee, roles=ROLES, dias=DIAS)

        employee.name = name
        employee.role = role
        employee.phone = request.form.get("phone", "").strip() or None
        employee.base_salary = float(request.form.get("base_salary") or 0)
        employee.active = request.form.get("active") == "on"
        for campo, valor in horario.items():
            setattr(employee, campo, valor)

        if request.form.get("quitar_pin") == "on":
            employee.set_pin(None)
        elif pin:
            employee.set_pin(pin)

        db.session.commit()
        flash("Personal actualizado.", "success")
        return redirect(url_for("employees.employees_list"))

    return render_template("employee_form.html", employee=employee, roles=ROLES, dias=DIAS)


@employees_bp.route("/<int:employee_id>/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def employee_delete(employee_id):
    employee = Employee.query.get_or_404(employee_id)
    employee.active = False
    db.session.commit()
    flash(f"'{employee.name}' desactivado.", "info")
    return redirect(url_for("employees.employees_list"))


@employees_bp.route("/<int:employee_id>/huellas/<int:fingerprint_id>/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def employee_fingerprint_delete(employee_id, fingerprint_id):
    employee = Employee.query.get_or_404(employee_id)
    fp = EmployeeFingerprint.query.filter_by(
        fingerprint_id=fingerprint_id, employee_id=employee.employee_id).first_or_404()
    etiqueta = fp.label
    db.session.delete(fp)
    db.session.commit()
    flash(f"Huella '{etiqueta}' eliminada de {employee.name}. "
          "El lector se actualizara en su proxima sincronizacion.", "info")
    return redirect(url_for("employees.employee_edit", employee_id=employee.employee_id))

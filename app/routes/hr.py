from datetime import datetime, date, timedelta
import csv
import io
import time

from flask import (Blueprint, render_template, request, redirect, url_for, flash,
                   Response, current_app)
from flask_login import login_required, current_user

from app.extensions import db
from app.models import Employee, Expense, Attendance, LeaveRequest, Advance
from app.utils import role_required, hora_local, fecha_local

hr_bp = Blueprint("hr", __name__, url_prefix="/rrhh")

LEAVE_TYPES = [("vacaciones", "Vacaciones"), ("permiso", "Permiso"),
               ("enfermedad", "Enfermedad"), ("otro", "Otro")]


def _employees():
    return Employee.query.filter_by(active=True).order_by(Employee.name).all()


def _parse_time(valor):
    valor = (valor or "").strip()
    if not valor:
        return None
    try:
        return datetime.strptime(valor, "%H:%M").time()
    except ValueError:
        return None


def _parse_date(valor):
    try:
        return datetime.strptime((valor or "").strip(), "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def _rango_mes_actual():
    hoy = fecha_local()
    return hoy.replace(day=1), hoy


def _validar_horario(check_in, check_out, lunch_out, lunch_in):
    """Devuelve un mensaje de error o None si las horas tienen sentido."""
    if lunch_out and not check_in:
        return "No puedes registrar la salida a almorzar sin una entrada."
    if lunch_in and not lunch_out:
        return "No puedes registrar el regreso del almuerzo sin la salida."
    if check_out and not check_in:
        return "No puedes registrar una salida sin una entrada."
    if check_in and check_out and check_out < check_in:
        return "La salida no puede ser antes de la entrada."
    if check_in and lunch_out and lunch_out < check_in:
        return "La salida a almorzar no puede ser antes de la entrada."
    if lunch_out and lunch_in and lunch_in < lunch_out:
        return "El regreso del almuerzo no puede ser antes de la salida."
    if check_out and lunch_in and lunch_in > check_out:
        return "El regreso del almuerzo no puede ser después de la salida."
    if check_out and lunch_out and lunch_out > check_out:
        return "La salida a almorzar no puede ser después de la salida."
    return None


def _fechas_justificadas(desde, hasta):
    """Fechas cubiertas por vacaciones/permisos aprobados, por empleado."""
    justificadas = {}
    permisos = LeaveRequest.query.filter(
        LeaveRequest.status == "aprobado",
        LeaveRequest.start_date <= hasta,
        LeaveRequest.end_date >= desde,
    ).all()
    for permiso in permisos:
        dia = max(permiso.start_date, desde)
        fin = min(permiso.end_date, hasta)
        while dia <= fin:
            justificadas.setdefault(permiso.employee_id, set()).add(dia)
            dia += timedelta(days=1)
    return justificadas


def _resumen_empleado(empleado, registros, desde, hasta, justificadas):
    """Totales de asistencia de un empleado en un rango de fechas."""
    hoy = fecha_local()
    limite = min(hasta, hoy)
    fechas_con_registro = {r.date for r in registros}
    dias_trabajados = len({r.date for r in registros if r.check_in})
    horas = round(sum(r.horas() or 0 for r in registros), 2)
    horas_esperadas = round(sum(r.expected_hours() or 0 for r in registros), 2)
    minutos_tarde = sum(r.late_minutes() or 0 for r in registros)
    minutos_anticipado = sum(r.early_leave_minutes() or 0 for r in registros)
    minutos_extra = sum(r.overtime_minutes() or 0 for r in registros)
    tardanzas = sum(1 for r in registros if (r.late_minutes() or 0) > 0)

    ausencias = 0
    just = justificadas.get(empleado.employee_id, set())
    dia = desde
    while dia <= limite:
        if (empleado.works_on(dia)
                and dia not in fechas_con_registro
                and dia not in just):
            ausencias += 1
        dia += timedelta(days=1)

    return {
        "empleado": empleado,
        "registros": registros,
        "dias_trabajados": dias_trabajados,
        "horas": horas,
        "horas_esperadas": horas_esperadas,
        "tardanzas": tardanzas,
        "minutos_tarde": minutos_tarde,
        "minutos_anticipado": minutos_anticipado,
        "minutos_extra": minutos_extra,
        "horas_extra": round(minutos_extra / 60, 2),
        "ausencias": ausencias,
    }



# =====================================================================
# RESUMEN
# =====================================================================

@hr_bp.route("/")
@login_required
@role_required("administrador")
def hr_home():
    total_personal = Employee.query.filter_by(active=True).count()
    asistencia_hoy = Attendance.query.filter_by(date=fecha_local()).count()
    vacaciones_pend = LeaveRequest.query.filter_by(status="pendiente").count()
    adelantos_pend = Advance.query.filter_by(status="pendiente").count()
    return render_template("hr_home.html",
                           total_personal=total_personal,
                           asistencia_hoy=asistencia_hoy,
                           vacaciones_pend=vacaciones_pend,
                           adelantos_pend=adelantos_pend)


# =====================================================================
# ASISTENCIA
# =====================================================================

@hr_bp.route("/asistencia")
@login_required
@role_required("administrador")
def hr_asistencia():
    employee_id = request.args.get("employee_id", "").strip()
    desde = request.args.get("desde", "").strip()
    hasta = request.args.get("hasta", "").strip()

    query = Attendance.query
    if employee_id:
        try:
            query = query.filter(Attendance.employee_id == int(employee_id))
        except ValueError:
            employee_id = ""
    if desde:
        query = query.filter(Attendance.date >= _parse_date(desde))
    if hasta:
        query = query.filter(Attendance.date <= _parse_date(hasta))

    registros = (query.order_by(Attendance.date.desc(), Attendance.attendance_id.desc())
                 .limit(500).all())
    total_horas = round(sum(r.horas() or 0 for r in registros), 2)
    tardanzas = sum(1 for r in registros if (r.late_minutes() or 0) > 0)
    horas_extra = round(sum(r.overtime_minutes() or 0 for r in registros) / 60, 2)
    return render_template(
        "hr_asistencia.html", registros=registros, employees=_employees(),
        selected_employee=employee_id, desde=desde, hasta=hasta,
        today=fecha_local().isoformat(), total_horas=total_horas,
        tardanzas=tardanzas, horas_extra=horas_extra,
    )


def _datos_asistencia_formulario():
    return {
        "check_in": _parse_time(request.form.get("check_in")),
        "check_out": _parse_time(request.form.get("check_out")),
        "lunch_out": _parse_time(request.form.get("lunch_out")),
        "lunch_in": _parse_time(request.form.get("lunch_in")),
    }


@hr_bp.route("/asistencia/nueva", methods=["POST"])
@login_required
@role_required("administrador")
def hr_asistencia_nueva():
    employee = Employee.query.get(request.form.get("employee_id")) if request.form.get("employee_id") else None
    fecha = _parse_date(request.form.get("date")) or fecha_local()
    if not employee:
        flash("Selecciona un empleado.", "danger")
        return redirect(url_for("hr.hr_asistencia"))

    datos = _datos_asistencia_formulario()
    error = _validar_horario(**datos)
    if error:
        flash(error, "danger")
        return redirect(url_for("hr.hr_asistencia"))

    reg = Attendance.query.filter_by(employee_id=employee.employee_id, date=fecha).first()
    notas = request.form.get("notes", "").strip() or None

    if reg:
        reg.check_in = datos["check_in"]
        reg.check_out = datos["check_out"]
        reg.lunch_out = datos["lunch_out"]
        reg.lunch_in = datos["lunch_in"]
        reg.notes = notas
        reg.edited_by = current_user.user_id
        reg.edited_at = datetime.now()
        flash("El registro de ese día ya existía: se actualizó.", "info")
    else:
        db.session.add(Attendance(
            employee_id=employee.employee_id,
            date=fecha,
            notes=notas,
            created_by=current_user.user_id,
            source="manual",
            **datos,
        ))
        flash("Asistencia registrada.", "success")

    db.session.commit()
    return redirect(url_for("hr.hr_asistencia"))


@hr_bp.route("/asistencia/<int:reg_id>/editar", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def hr_asistencia_editar(reg_id):
    reg = Attendance.query.get_or_404(reg_id)

    if request.method == "POST":
        fecha = _parse_date(request.form.get("date")) or reg.date
        datos = _datos_asistencia_formulario()
        error = _validar_horario(**datos)
        if error:
            flash(error, "danger")
            return redirect(url_for("hr.hr_asistencia_editar", reg_id=reg.attendance_id))

        otro = (Attendance.query
                .filter(Attendance.employee_id == reg.employee_id,
                        Attendance.date == fecha,
                        Attendance.attendance_id != reg.attendance_id)
                .first())
        if otro:
            flash("Ese empleado ya tiene otro registro en esa fecha.", "danger")
            return redirect(url_for("hr.hr_asistencia_editar", reg_id=reg.attendance_id))

        reg.date = fecha
        reg.check_in = datos["check_in"]
        reg.check_out = datos["check_out"]
        reg.lunch_out = datos["lunch_out"]
        reg.lunch_in = datos["lunch_in"]
        reg.notes = request.form.get("notes", "").strip() or None
        reg.edited_by = current_user.user_id
        reg.edited_at = datetime.now()
        db.session.commit()
        flash("Registro actualizado.", "success")
        return redirect(url_for("hr.hr_asistencia"))

    return render_template("hr_asistencia_editar.html", reg=reg)


@hr_bp.route("/asistencia/<int:reg_id>/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def hr_asistencia_eliminar(reg_id):
    reg = Attendance.query.get_or_404(reg_id)
    db.session.delete(reg)
    db.session.commit()
    flash("Registro de asistencia eliminado.", "info")
    return redirect(url_for("hr.hr_asistencia"))


# =====================================================================
# VACACIONES Y PERMISOS
# =====================================================================

@hr_bp.route("/vacaciones")
@login_required
@role_required("administrador")
def hr_vacaciones():
    registros = LeaveRequest.query.order_by(LeaveRequest.start_date.desc(), LeaveRequest.leave_id.desc()).limit(300).all()
    return render_template("hr_vacaciones.html", registros=registros, employees=_employees(),
                           tipos=LEAVE_TYPES, today=fecha_local().isoformat())


@hr_bp.route("/vacaciones/nueva", methods=["POST"])
@login_required
@role_required("administrador")
def hr_vacaciones_nueva():
    employee = Employee.query.get(request.form.get("employee_id")) if request.form.get("employee_id") else None
    start = _parse_date(request.form.get("start_date"))
    end = _parse_date(request.form.get("end_date")) or start
    tipo = request.form.get("type", "permiso")
    if tipo not in [t[0] for t in LEAVE_TYPES]:
        tipo = "permiso"
    if not employee or not start:
        flash("Selecciona el empleado y la fecha de inicio.", "danger")
        return redirect(url_for("hr.hr_vacaciones"))
    if end < start:
        end = start

    db.session.add(LeaveRequest(
        employee_id=employee.employee_id, type=tipo,
        start_date=start, end_date=end,
        reason=request.form.get("reason", "").strip() or None,
        status="pendiente", created_by=current_user.user_id,
    ))
    db.session.commit()
    flash("Solicitud registrada.", "success")
    return redirect(url_for("hr.hr_vacaciones"))


@hr_bp.route("/vacaciones/<int:leave_id>/estado", methods=["POST"])
@login_required
@role_required("administrador")
def hr_vacaciones_estado(leave_id):
    reg = LeaveRequest.query.get_or_404(leave_id)
    nuevo = request.form.get("status", "")
    if nuevo in ("pendiente", "aprobado", "rechazado"):
        reg.status = nuevo
        db.session.commit()
        flash(f"Solicitud {reg.status_label()}.", "success")
    return redirect(url_for("hr.hr_vacaciones"))


@hr_bp.route("/vacaciones/<int:leave_id>/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def hr_vacaciones_eliminar(leave_id):
    db.session.delete(LeaveRequest.query.get_or_404(leave_id))
    db.session.commit()
    flash("Solicitud eliminada.", "info")
    return redirect(url_for("hr.hr_vacaciones"))


# =====================================================================
# ADELANTOS Y PRESTAMOS
# =====================================================================

@hr_bp.route("/adelantos")
@login_required
@role_required("administrador")
def hr_adelantos():
    registros = Advance.query.order_by(Advance.date.desc(), Advance.advance_id.desc()).limit(300).all()
    total_pend = sum(float(a.amount) for a in registros if a.status == "pendiente")
    return render_template("hr_adelantos.html", registros=registros, employees=_employees(),
                           total_pendiente=total_pend, today=fecha_local().isoformat())


@hr_bp.route("/adelantos/nuevo", methods=["POST"])
@login_required
@role_required("administrador")
def hr_adelantos_nuevo():
    employee = Employee.query.get(request.form.get("employee_id")) if request.form.get("employee_id") else None
    fecha = _parse_date(request.form.get("date")) or fecha_local()
    try:
        monto = float(request.form.get("amount") or 0)
    except (TypeError, ValueError):
        monto = 0
    kind = request.form.get("kind", "adelanto")
    if kind not in ("adelanto", "prestamo"):
        kind = "adelanto"
    if not employee or monto <= 0:
        flash("Selecciona el empleado y un monto mayor a cero.", "danger")
        return redirect(url_for("hr.hr_adelantos"))

    db.session.add(Advance(
        employee_id=employee.employee_id, date=fecha, amount=monto, kind=kind,
        description=request.form.get("description", "").strip() or None,
        status="pendiente", created_by=current_user.user_id,
    ))
    db.session.commit()
    flash(f"{'Adelanto' if kind == 'adelanto' else 'Préstamo'} registrado.", "success")
    return redirect(url_for("hr.hr_adelantos"))


@hr_bp.route("/adelantos/<int:adv_id>/estado", methods=["POST"])
@login_required
@role_required("administrador")
def hr_adelantos_estado(adv_id):
    reg = Advance.query.get_or_404(adv_id)
    reg.status = "descontado" if reg.status == "pendiente" else "pendiente"
    db.session.commit()
    flash(f"Marcado como {reg.status_label()}.", "success")
    return redirect(url_for("hr.hr_adelantos"))


@hr_bp.route("/adelantos/<int:adv_id>/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def hr_adelantos_eliminar(adv_id):
    db.session.delete(Advance.query.get_or_404(adv_id))
    db.session.commit()
    flash("Registro eliminado.", "info")
    return redirect(url_for("hr.hr_adelantos"))


# =====================================================================
# HISTORIAL DE PAGOS (sueldos registrados como gastos)
# =====================================================================

@hr_bp.route("/pagos")
@login_required
@role_required("administrador")
def hr_pagos():
    employee_id = request.args.get("employee_id", "").strip()
    desde = request.args.get("desde", "").strip()
    hasta = request.args.get("hasta", "").strip()

    query = Expense.query.filter(Expense.category == "sueldos")
    if employee_id:
        try:
            query = query.filter(Expense.employee_id == int(employee_id))
        except ValueError:
            employee_id = ""
    if desde:
        query = query.filter(Expense.expense_date >= _parse_date(desde))
    if hasta:
        query = query.filter(Expense.expense_date <= _parse_date(hasta))

    pagos = query.order_by(Expense.expense_date.desc(), Expense.expense_id.desc()).limit(300).all()
    total = sum(float(p.amount) for p in pagos)
    return render_template("hr_pagos.html", pagos=pagos, total=total, employees=_employees(),
                           selected_employee=employee_id, desde=desde, hasta=hasta)


# =====================================================================
# REPORTE DE ASISTENCIA (resumen por empleado + exportacion CSV)
# =====================================================================

def _reporte_asistencia_data():
    employee_id = request.args.get("employee_id", "").strip()
    desde = _parse_date(request.args.get("desde"))
    hasta = _parse_date(request.args.get("hasta"))
    if not desde or not hasta:
        inicio_mes, hoy = _rango_mes_actual()
        desde = desde or inicio_mes
        hasta = hasta or hoy
    if hasta < desde:
        desde, hasta = hasta, desde

    query = Attendance.query.filter(Attendance.date >= desde, Attendance.date <= hasta)
    if employee_id:
        try:
            query = query.filter(Attendance.employee_id == int(employee_id))
        except ValueError:
            employee_id = ""
    registros = query.order_by(Attendance.date, Attendance.employee_id).all()

    if employee_id:
        try:
            emp = Employee.query.get(int(employee_id))
            empleados = [emp] if emp else []
        except ValueError:
            empleados = []
    else:
        empleados = Employee.query.filter_by(active=True).order_by(Employee.name).all()
        ids_activos = {e.employee_id for e in empleados}
        ids_con_registro = {r.employee_id for r in registros} - ids_activos
        if ids_con_registro:
            empleados += Employee.query.filter(Employee.employee_id.in_(ids_con_registro)).all()
        empleados.sort(key=lambda e: (e.name or "").lower())

    por_empleado = {}
    for reg in registros:
        por_empleado.setdefault(reg.employee_id, []).append(reg)

    justificadas = _fechas_justificadas(desde, hasta)
    filas = [_resumen_empleado(emp, por_empleado.get(emp.employee_id, []),
                               desde, hasta, justificadas)
             for emp in empleados]
    totales = {
        "dias_trabajados": sum(f["dias_trabajados"] for f in filas),
        "horas": round(sum(f["horas"] for f in filas), 2),
        "horas_esperadas": round(sum(f["horas_esperadas"] for f in filas), 2),
        "tardanzas": sum(f["tardanzas"] for f in filas),
        "minutos_tarde": sum(f["minutos_tarde"] for f in filas),
        "minutos_anticipado": sum(f["minutos_anticipado"] for f in filas),
        "horas_extra": round(sum(f["horas_extra"] for f in filas), 2),
        "ausencias": sum(f["ausencias"] for f in filas),
    }
    return {
        "filas": filas, "registros": registros, "empleados": empleados,
        "desde": desde, "hasta": hasta, "employee_id": employee_id,
        "totales": totales,
    }


@hr_bp.route("/asistencia/reporte")
@login_required
@role_required("administrador")
def hr_asistencia_reporte():
    return render_template("hr_asistencia_reporte.html", **_reporte_asistencia_data())


@hr_bp.route("/asistencia/reporte.csv")
@login_required
@role_required("administrador")
def hr_asistencia_reporte_csv():
    data = _reporte_asistencia_data()
    salida = io.StringIO()
    salida.write("\ufeff")  # BOM para que Excel respete los acentos
    writer = csv.writer(salida, delimiter=";")
    writer.writerow([
        "Empleado", "Fecha", "Entrada", "Salida", "Almuerzo salida",
        "Almuerzo regreso", "Horas", "Horas esperadas", "Atraso (min)",
        "Salida anticipada (min)", "Extra (min)", "Origen", "Nota",
    ])
    for reg in data["registros"]:
        writer.writerow([
            reg.employee.name,
            reg.date.strftime("%d/%m/%Y"),
            reg.check_in.strftime("%H:%M") if reg.check_in else "",
            reg.check_out.strftime("%H:%M") if reg.check_out else "",
            reg.lunch_out.strftime("%H:%M") if reg.lunch_out else "",
            reg.lunch_in.strftime("%H:%M") if reg.lunch_in else "",
            reg.horas() if reg.horas() is not None else "",
            reg.expected_hours() if reg.expected_hours() is not None else "",
            reg.late_minutes() if reg.late_minutes() is not None else "",
            reg.early_leave_minutes() if reg.early_leave_minutes() is not None else "",
            reg.overtime_minutes() if reg.overtime_minutes() is not None else "",
            "QR" if reg.source == "qr" else "Manual",
            reg.notes or "",
        ])
    nombre = f"asistencia_{data['desde'].isoformat()}_{data['hasta'].isoformat()}.csv"
    return Response(
        salida.getvalue(), mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={nombre}"},
    )


# =====================================================================
# NOMINA (pre-calculo de sueldos a partir de la asistencia)
# =====================================================================

@hr_bp.route("/nomina", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def hr_nomina():
    desde = _parse_date(request.values.get("desde")) or _rango_mes_actual()[0]
    hasta = _parse_date(request.values.get("hasta")) or fecha_local()
    if hasta < desde:
        desde, hasta = hasta, desde

    empleados = _employees()
    registros = (Attendance.query
                 .filter(Attendance.date >= desde, Attendance.date <= hasta)
                 .order_by(Attendance.date).all())
    por_empleado = {}
    for reg in registros:
        por_empleado.setdefault(reg.employee_id, []).append(reg)
    justificadas = _fechas_justificadas(desde, hasta)

    filas = []
    for emp in empleados:
        resumen = _resumen_empleado(emp, por_empleado.get(emp.employee_id, []),
                                    desde, hasta, justificadas)
        base = float(emp.base_salary or 0)
        valor_dia = base / 30 if base else 0
        horas_dia = emp.daily_expected_hours() or 8
        valor_hora = (base / 30 / horas_dia) if base else 0
        adelantos = sum(float(a.amount or 0) for a in
                        Advance.query.filter_by(employee_id=emp.employee_id,
                                                status="pendiente").all())
        descuento_faltas = valor_dia * resumen["ausencias"]
        pago_extra = valor_hora * 1.5 * resumen["horas_extra"]
        sugerido = max(0, base - descuento_faltas + pago_extra - adelantos)
        filas.append({
            **resumen,
            "base": round(base, 2),
            "valor_dia": round(valor_dia, 2),
            "valor_hora": round(valor_hora, 2),
            "adelantos": round(adelantos, 2),
            "descuento_faltas": round(descuento_faltas, 2),
            "pago_extra": round(pago_extra, 2),
            "sugerido": round(sugerido, 2),
        })

    if request.method == "POST":
        pagos = 0
        descontar = request.form.get("descontar_adelantos") == "on"
        metodo = request.form.get("payment_method", "efectivo")
        if metodo not in ("efectivo", "transferencia", "cheque", "otro"):
            metodo = "efectivo"
        for fila in filas:
            emp = fila["empleado"]
            if request.form.get(f"pagar_{emp.employee_id}") != "on":
                continue
            try:
                monto = float(request.form.get(f"monto_{emp.employee_id}") or 0)
            except ValueError:
                monto = 0
            if monto <= 0:
                continue
            db.session.add(Expense(
                expense_date=hasta,
                category="sueldos",
                description=(f"Nómina {desde.strftime('%d/%m/%Y')} - "
                             f"{hasta.strftime('%d/%m/%Y')}"),
                amount=round(monto, 2),
                employee_id=emp.employee_id,
                created_by=current_user.user_id,
                payment_method=metodo,
            ))
            if descontar:
                for adelanto in Advance.query.filter_by(
                        employee_id=emp.employee_id, status="pendiente").all():
                    adelanto.status = "descontado"
            pagos += 1
        if pagos:
            db.session.commit()
            flash(f"{pagos} pago(s) de sueldo registrados en Gastos.", "success")
        else:
            flash("No seleccionaste ningún empleado para pagar.", "warning")
        return redirect(url_for("hr.hr_pagos"))

    return render_template("hr_nomina.html", filas=filas, desde=desde, hasta=hasta)



# =====================================================================
# ASISTENCIA POR QR (pagina publica de marcado)
# =====================================================================

# Limite de intentos de PIN (evita que alguien adivine el PIN de otro).
PIN_INTENTOS_MAX = 5
PIN_BLOQUEO_SEGUNDOS = 600
_intentos_pin = {}


def _clave_intento(employee_id):
    ip = (request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
          or request.remote_addr or "?")
    return f"{employee_id}:{ip}"


def _pin_bloqueado(clave):
    ahora = time.monotonic()
    for k in [k for k, v in _intentos_pin.items() if ahora - v["ultimo"] > PIN_BLOQUEO_SEGUNDOS]:
        _intentos_pin.pop(k, None)
    datos = _intentos_pin.get(clave)
    if not datos:
        return 0
    if ahora - datos["ultimo"] > PIN_BLOQUEO_SEGUNDOS:
        _intentos_pin.pop(clave, None)
        return 0
    if datos["fallos"] >= PIN_INTENTOS_MAX:
        return int(PIN_BLOQUEO_SEGUNDOS - (ahora - datos["ultimo"]))
    return 0


def _registrar_fallo(clave):
    datos = _intentos_pin.setdefault(clave, {"fallos": 0, "ultimo": time.monotonic()})
    datos["fallos"] += 1
    datos["ultimo"] = time.monotonic()


def _estado_hoy(employee_id):
    hoy = fecha_local()
    reg = (Attendance.query.filter_by(employee_id=employee_id, date=hoy)
           .order_by(Attendance.attendance_id.desc()).first())
    estado = "sin"
    if reg and reg.check_in and reg.check_out:
        estado = "fuera"
    elif reg and reg.check_in:
        estado = "dentro"
    return {
        "estado": estado,
        "lunch_out": bool(reg and reg.lunch_out),
        "lunch_in": bool(reg and reg.lunch_in),
    }


@hr_bp.route("/checkin")
def hr_checkin():
    """Pagina publica (se abre al escanear el QR). El empleado marca entrada/salida."""
    employees = Employee.query.filter_by(active=True).order_by(Employee.name).all()
    preselect = request.args.get("emp", "")
    estados = {e.employee_id: _estado_hoy(e.employee_id) for e in employees}
    return render_template("hr_checkin.html", employees=employees, estados=estados, preselect=preselect)


@hr_bp.route("/checkin/marcar", methods=["POST"])
def hr_checkin_marcar():
    emp = Employee.query.get(request.form.get("employee_id")) if request.form.get("employee_id") else None
    accion = request.form.get("accion", "entrada")
    pin = request.form.get("pin", "").strip()

    if not emp or not emp.active:
        flash("Empleado no válido.", "danger")
        return redirect(url_for("hr.hr_checkin"))

    if not emp.has_pin():
        flash(f"{emp.name} no tiene PIN configurado. Pide al administrador que se lo asigne.", "warning")
        return redirect(url_for("hr.hr_checkin", emp=emp.employee_id))

    clave = _clave_intento(emp.employee_id)
    espera = _pin_bloqueado(clave)
    if espera:
        flash(f"Demasiados intentos fallidos. Espera {max(1, espera // 60)} minuto(s) "
              f"o pide ayuda al administrador.", "danger")
        return redirect(url_for("hr.hr_checkin", emp=emp.employee_id))

    if not emp.check_pin(pin):
        _registrar_fallo(clave)
        restantes = max(0, PIN_INTENTOS_MAX - _intentos_pin[clave]["fallos"])
        flash(f"PIN incorrecto para {emp.name}. "
              f"Te quedan {restantes} intento(s).", "danger")
        return redirect(url_for("hr.hr_checkin", emp=emp.employee_id))

    _intentos_pin.pop(clave, None)

    hoy = fecha_local()
    ahora = hora_local()
    reg = Attendance.query.filter_by(employee_id=emp.employee_id, date=hoy).first()
    ip = (request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
          or request.remote_addr or "")[:45]

    if accion == "entrada":
        if reg and reg.check_in:
            flash(f"{emp.name} ya registró su entrada hoy.", "warning")
        else:
            if not reg:
                reg = Attendance(employee_id=emp.employee_id, date=hoy, created_by=None)
                db.session.add(reg)
            reg.check_in = ahora
            reg.source = "qr"
            reg.ip = ip or None
            db.session.commit()
            flash(f"✅ Entrada registrada: {emp.name} a las {ahora.strftime('%H:%M')}.", "success")

    elif accion == "almuerzo_salida":
        if not reg or not reg.check_in:
            flash(f"No hay entrada registrada hoy para {emp.name}.", "warning")
        elif reg.check_out:
            flash(f"{emp.name} ya cerró su jornada hoy.", "warning")
        elif reg.lunch_out:
            flash(f"{emp.name} ya registró su salida a almorzar.", "warning")
        else:
            reg.lunch_out = ahora
            reg.source = "qr"
            reg.ip = ip or None
            db.session.commit()
            flash(f"🍽️ Salida a almorzar: {emp.name} a las {ahora.strftime('%H:%M')}.", "success")

    elif accion == "almuerzo_regreso":
        if not reg or not reg.lunch_out:
            flash(f"No hay salida a almorzar registrada para {emp.name}.", "warning")
        elif reg.lunch_in:
            flash(f"{emp.name} ya registró su regreso del almuerzo.", "warning")
        elif reg.check_out:
            flash(f"{emp.name} ya cerró su jornada hoy.", "warning")
        else:
            reg.lunch_in = ahora
            reg.source = "qr"
            reg.ip = ip or None
            db.session.commit()
            flash(f"✅ Regreso de almuerzo: {emp.name} a las {ahora.strftime('%H:%M')}.", "success")

    else:  # salida
        if not reg or not reg.check_in:
            flash(f"No hay entrada registrada hoy para {emp.name}.", "warning")
        elif reg.check_out:
            flash(f"{emp.name} ya registró su salida hoy.", "warning")
        elif reg.lunch_out and not reg.lunch_in:
            flash(f"{emp.name} debe marcar primero el regreso del almuerzo.", "warning")
        else:
            reg.check_out = ahora
            reg.source = "qr"
            reg.ip = ip or None
            db.session.commit()
            flash(f"🏁 Salida registrada: {emp.name} a las {ahora.strftime('%H:%M')}.", "success")

    return redirect(url_for("hr.hr_checkin", emp=emp.employee_id))


@hr_bp.route("/qr")
@login_required
@role_required("administrador")
def hr_qr():
    """Muestra el QR para imprimir y ponerlo en la entrada."""
    base = (current_app.config.get("PUBLIC_URL") or request.url_root).rstrip("/")
    checkin_url = base + url_for("hr.hr_checkin")
    employees = Employee.query.filter_by(active=True).order_by(Employee.name).all()
    emp_urls = [(e, base + url_for("hr.hr_checkin") + "?emp=" + str(e.employee_id)) for e in employees]
    return render_template("hr_qr.html", checkin_url=checkin_url, emp_urls=emp_urls,
                           base_es_local=("localhost" in base or "127.0.0.1" in base))


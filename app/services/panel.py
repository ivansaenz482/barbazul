"""Servicios centrales del Panel Maestro: pagos, metricas y bitacora."""
import calendar
import json
import time
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import requests
from flask import current_app

from app.extensions import db
from app.models import Actividad, Cliente, Metrica, MODOS_SISTEMA, Pago


# ---------------------------------------------------------------------------
# Fechas / periodos
# ---------------------------------------------------------------------------
def add_months(fecha, months):
    """Suma meses a una fecha respetando el ultimo dia del mes."""
    if not fecha:
        return None
    meses_totales = (fecha.year * 12 + (fecha.month - 1)) + int(months)
    anio, mes0 = divmod(meses_totales, 12)
    mes = mes0 + 1
    dia = min(fecha.day, calendar.monthrange(anio, mes)[1])
    return date(anio, mes, dia)


def meses_por_plan(plan):
    return 12 if plan == "anual" else 1


def parse_fecha(valor):
    if not valor:
        return None
    if isinstance(valor, date) and not isinstance(valor, datetime):
        return valor
    if isinstance(valor, datetime):
        return valor.date()
    texto = str(valor).strip()
    if not texto:
        return None
    for formato in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(texto[:10], formato).date()
        except ValueError:
            continue
    return None


def parse_datetime(valor):
    if not valor:
        return None
    if isinstance(valor, datetime):
        return valor.replace(tzinfo=None)
    texto = str(valor).strip()
    if not texto:
        return None
    try:
        return datetime.fromisoformat(texto.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def parse_decimal(valor, default=Decimal("0")):
    try:
        return Decimal(str(valor).replace(",", ".")).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Bitacora
# ---------------------------------------------------------------------------
def registrar_actividad(admin, accion, detalle="", cliente_id=None):
    a = Actividad(
        admin_id=getattr(admin, "id", None),
        admin_nombre=getattr(admin, "nombre", None) or getattr(admin, "email", None),
        accion=accion,
        detalle=(detalle or "")[:400],
        cliente_id=cliente_id,
    )
    db.session.add(a)
    return a


# ---------------------------------------------------------------------------
# Pagos
# ---------------------------------------------------------------------------
def proximo_vencimiento(cliente, base=None, meses=None):
    """Calcula el siguiente pago a partir de la fecha de corte."""
    hoy = date.today()
    base = base or cliente.proximo_pago or hoy
    # Si esta vencido, el nuevo periodo corre desde la fecha de pago (hoy)
    if base < hoy:
        base = hoy
    return add_months(base, meses or meses_por_plan(cliente.plan))


def registrar_pago(cliente, monto, fecha_pago, metodo, referencia="",
                   notas="", admin=None, meses=None, actualizar_vencimiento=True):
    monto_dec = parse_decimal(monto)
    fecha_pago = parse_fecha(fecha_pago) or date.today()
    base = cliente.proximo_pago or fecha_pago
    if base < fecha_pago:
        base = fecha_pago
    hasta = add_months(base, meses or meses_por_plan(cliente.plan))

    pago = Pago(
        cliente_id=cliente.id,
        monto=monto_dec,
        fecha_pago=fecha_pago,
        periodo_desde=base,
        periodo_hasta=hasta,
        metodo=(metodo or "transferencia").strip().lower(),
        referencia=(referencia or "").strip()[:120] or None,
        notas=(notas or "").strip() or None,
        creado_por=getattr(admin, "id", None),
    )
    db.session.add(pago)
    if actualizar_vencimiento:
        cliente.proximo_pago = hasta
    registrar_actividad(
        admin, "pago_registrado",
        f"Pago de ${monto_dec} para {cliente.nombre_comercial} ({fecha_pago})",
        cliente_id=cliente.id,
    )
    db.session.commit()
    return pago


# ---------------------------------------------------------------------------
# Metricas del sistema de cada cliente
# ---------------------------------------------------------------------------
def _entero(valor):
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


def _a_decimal(valor):
    try:
        return Decimal(str(valor or 0)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0.00")


def sincronizar_cliente(cliente, timeout=None):
    """Consulta GET {app_url}/api/metricas y guarda el resultado."""
    timeout = timeout or current_app.config.get("METRICAS_TIMEOUT", 8)
    inicio = time.perf_counter()
    m = Metrica(cliente_id=cliente.id, capturada_en=datetime.now(), ok=False)

    if not cliente.app_url:
        m.mensaje_error = "El cliente no tiene URL del sistema configurada."
        db.session.add(m)
        db.session.commit()
        return m

    url = cliente.app_url.rstrip("/") + "/api/metricas"
    headers = {
        "X-Metricas-Token": cliente.metricas_token or "",
        "Accept": "application/json",
        "User-Agent": "NovaSysT-Panel/1.0",
    }
    try:
        r = requests.get(url, headers=headers, timeout=timeout, allow_redirects=False)
        m.codigo_http = r.status_code
        m.latencia_ms = int((time.perf_counter() - inicio) * 1000)

        if r.status_code == 200:
            data = r.json()
            m.ok = True
            m.estado_texto = str(data.get("estado") or "ok")[:30]
            m.usuarios_activos = _entero(data.get("usuarios_activos"))
            m.ventas_mes = _a_decimal(data.get("ventas_mes"))
            m.facturas_mes = _entero(data.get("facturas_mes"))
            m.notas_venta_mes = _entero(data.get("notas_venta_mes"))
            m.productos_total = _entero(data.get("productos_total"))
            m.productos_stock_bajo = _entero(data.get("productos_stock_bajo"))
            m.ultimo_acceso = parse_datetime(data.get("ultimo_acceso"))
            m.certificado_vence = parse_fecha(data.get("certificado_sri_vence"))
            m.certificado_estado = (str(data.get("certificado_estado") or "")[:40] or None)
            m.sri_ambiente = (str(data.get("sri_ambiente") or "")[:30] or None)
            m.ultimo_respaldo = parse_fecha(data.get("ultimo_respaldo"))
            m.version = (str(data.get("version") or "")[:40] or None)
            m.payload_json = json.dumps(data, ensure_ascii=False)[:8000]
        else:
            detalle = ""
            try:
                cuerpo = r.json()
                detalle = cuerpo.get("error") or cuerpo.get("message") or ""
            except Exception:
                detalle = (r.text or "")[:120]
            m.mensaje_error = f"HTTP {r.status_code}: {detalle}".strip()[:300]
    except requests.Timeout:
        m.latencia_ms = int((time.perf_counter() - inicio) * 1000)
        m.mensaje_error = "Tiempo de espera agotado al conectar con el sistema."
    except requests.RequestException as exc:
        m.latencia_ms = int((time.perf_counter() - inicio) * 1000)
        m.mensaje_error = f"Sin conexión: {type(exc).__name__}"
    except ValueError:
        m.mensaje_error = "El sistema respondió algo que no es JSON válido."

    db.session.add(m)
    db.session.commit()
    return m


# ---------------------------------------------------------------------------
# Control remoto del sistema del cliente (Fase 2)
# ---------------------------------------------------------------------------
ACCION_A_MODO = {
    "activar": "activo",
    "reactivar": "activo",
    "activo": "activo",
    "solo_lectura": "solo_lectura",
    "sololectura": "solo_lectura",
    "suspender": "suspendido",
    "suspendido": "suspendido",
}

MENSAJES_CONTROL = {
    "activo": "El sistema fue reactivado. Ya puedes operar con normalidad.",
    "solo_lectura": (
        "Sistema en modo solo lectura: puedes consultar y exportar información, "
        "pero no guardar cambios ni emitir nuevas ventas."
    ),
    "suspendido": (
        "Sistema suspendido. Contacta a NovaSysT para regularizar tu suscripción."
    ),
}


def enviar_control(cliente, accion, mensaje="", admin=None, timeout=None):
    """Ordena al sistema del cliente cambiar su estado de licencia.

    Devuelve (ok, detalle). Si falla la comunicación, NO cambia el estado
    local y guarda el error para mostrarlo en la ficha del cliente.
    """
    modo = ACCION_A_MODO.get((accion or "").strip().lower())
    if not modo:
        return False, "Acción no válida."
    if not cliente.app_url:
        return False, "El cliente no tiene URL del sistema configurada."
    if not cliente.control_token:
        return False, "El cliente no tiene token de control. Genera uno en la ficha."

    mensaje_final = (mensaje or "").strip()[:250] or MENSAJES_CONTROL[modo]
    url = cliente.app_url.rstrip("/") + "/api/control"
    headers = {
        "X-Control-Token": cliente.control_token,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "NovaSysT-Panel/2.0",
    }
    timeout = timeout or current_app.config.get("METRICAS_TIMEOUT", 8)

    try:
        r = requests.post(
            url,
            json={"estado": modo, "mensaje": mensaje_final},
            headers=headers,
            timeout=timeout,
            allow_redirects=False,
        )
        if r.status_code == 200:
            try:
                data = r.json()
            except ValueError:
                data = {}
            estado_remoto = data.get("estado")
            cliente.modo_sistema = (
                estado_remoto if estado_remoto in MODOS_SISTEMA else modo
            )
            cliente.mensaje_suspension = (
                data.get("mensaje") or mensaje_final or None
            )[:255]
            cliente.ultimo_control_en = datetime.now()
            cliente.ultimo_error_control = None
            registrar_actividad(
                admin, "control_sistema",
                f"{cliente.nombre_comercial}: sistema → {cliente.modo_sistema_label}",
                cliente_id=cliente.id,
            )
            db.session.commit()
            return True, f"Orden aplicada: el sistema quedó en «{cliente.modo_sistema_label}»."

        detalle = ""
        try:
            cuerpo = r.json()
            detalle = cuerpo.get("error") or cuerpo.get("message") or ""
        except ValueError:
            detalle = (r.text or "")[:120]
        error = f"HTTP {r.status_code}: {detalle}".strip()[:255]
    except requests.Timeout:
        error = "Tiempo de espera agotado al contactar el sistema del cliente."
    except requests.RequestException as exc:
        error = f"Sin conexión con el sistema del cliente: {type(exc).__name__}"

    cliente.ultimo_error_control = error
    registrar_actividad(
        admin, "control_fallido",
        f"{cliente.nombre_comercial}: {error}", cliente_id=cliente.id,
    )
    db.session.commit()
    return False, error


def resumen_clientes():
    """Metricas rapidas para las tarjetas del dashboard."""
    clientes = Cliente.query.all()
    return {
        "total": len(clientes),
        "activos": sum(1 for c in clientes if c.estado == "activo"),
        "prueba": sum(1 for c in clientes if c.estado == "prueba"),
        "suspendidos": sum(1 for c in clientes if c.estado == "suspendido"),
        "cancelados": sum(1 for c in clientes if c.estado == "cancelado"),
        "mrr": round(sum(c.mrr for c in clientes), 2),
    }

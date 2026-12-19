"""
Control remoto del sistema desde el Panel Maestro NovaSysT.

GET  /api/control  -> consulta el estado actual de licencia.
POST /api/control  -> cambia el estado: activo | solo_lectura | suspendido.

Protegido con el header X-Control-Token (o Authorization: Bearer ...)
comparado con la variable de entorno CONTROL_TOKEN. Es independiente de
METRICAS_TOKEN (lectura de metricas).
"""
import hmac
from datetime import datetime

from flask import (Blueprint, current_app, jsonify, redirect, render_template,
                   request, url_for)
from flask_login import current_user

from app.extensions import db
from app.models import AuditLog, CompanySetting

control_bp = Blueprint("control", __name__)

ESTADOS_VALIDOS = ("activo", "solo_lectura", "suspendido")
ALIAS_ACCION = {
    "activar": "activo",
    "reactivar": "activo",
    "activo": "activo",
    "solo_lectura": "solo_lectura",
    "sololectura": "solo_lectura",
    "suspender": "suspendido",
    "suspendido": "suspendido",
}
MENSAJES_POR_DEFECTO = {
    "activo": "El sistema fue reactivado. Ya puedes operar con normalidad.",
    "solo_lectura": "Sistema en modo solo lectura: puedes consultar y exportar información, pero no guardar cambios ni emitir nuevas ventas.",
    "suspendido": "Sistema suspendido. Contacta a NovaSysT para regularizar tu suscripción.",
}


def _token_ok():
    """True/False, o None si el control remoto no esta configurado."""
    esperado = (current_app.config.get("CONTROL_TOKEN") or "").strip()
    if not esperado:
        return None
    recibido = (request.headers.get("X-Control-Token") or "").strip()
    if not recibido:
        autorizacion = request.headers.get("Authorization", "")
        if autorizacion.lower().startswith("bearer "):
            recibido = autorizacion[7:].strip()
    return hmac.compare_digest(recibido, esperado)


def _estado_actual():
    cfg = CompanySetting.actual()
    estado = (cfg.licencia_estado if cfg else None) or "activo"
    estado = str(estado).strip().lower()
    if estado not in ESTADOS_VALIDOS:
        estado = "activo"
    mensaje = cfg.licencia_mensaje if cfg else None
    actualizado = cfg.licencia_actualizada_en if cfg else None
    return estado, mensaje, actualizado


def _con_cache(respuesta):
    respuesta.headers["Cache-Control"] = "no-store"
    return respuesta


@control_bp.route("/api/control", methods=["GET", "POST"])
def api_control():
    autorizado = _token_ok()
    if autorizado is None:
        return _con_cache(jsonify({
            "error": "Control remoto no configurado. Define CONTROL_TOKEN en este sistema."
        })), 503
    if not autorizado:
        return _con_cache(jsonify({"error": "Token de control inválido o ausente."})), 401

    if request.method == "GET":
        estado, mensaje, actualizado = _estado_actual()
        return _con_cache(jsonify({
            "ok": True,
            "estado": estado,
            "mensaje": mensaje,
            "actualizado_en": actualizado.isoformat(timespec="seconds") if actualizado else None,
        }))

    datos = request.get_json(silent=True)
    if not isinstance(datos, dict):
        return _con_cache(jsonify({"error": "Envía un JSON válido con 'estado'."})), 400

    estado = str(datos.get("estado") or "").strip().lower()
    if not estado:
        estado = ALIAS_ACCION.get(str(datos.get("accion") or "").strip().lower(), "")
    if estado not in ESTADOS_VALIDOS:
        return _con_cache(jsonify({
            "error": "Estado no válido. Usa: activo, solo_lectura o suspendido."
        })), 400

    mensaje = str(datos.get("mensaje") or "").strip()[:250]
    if not mensaje:
        mensaje = MENSAJES_POR_DEFECTO[estado]

    cfg = CompanySetting.actual()
    if cfg is None:
        cfg = CompanySetting()
        db.session.add(cfg)
    cfg.licencia_estado = estado
    cfg.licencia_mensaje = mensaje
    cfg.licencia_actualizada_en = datetime.now()

    db.session.add(AuditLog(
        username="Panel Maestro",
        accion="licencia_estado",
        detalle=f"Estado del sistema cambiado a '{estado}': {mensaje}"[:500],
    ))
    db.session.commit()
    return _con_cache(jsonify({
        "ok": True,
        "estado": cfg.licencia_estado,
        "mensaje": cfg.licencia_mensaje,
        "actualizado_en": cfg.licencia_actualizada_en.isoformat(timespec="seconds"),
    }))


@control_bp.route("/licencia")
def aviso():
    """Pagina que ve el cliente cuando su sistema esta suspendido."""
    estado, mensaje, actualizado = _estado_actual()
    if estado != "suspendido":
        if current_user.is_authenticated:
            return redirect(url_for("main.dashboard"))
        return redirect(url_for("auth.login"))

    cfg = CompanySetting.actual()
    system_name = (cfg.system_name if cfg and cfg.system_name else "NovaSysT")
    return render_template(
        "licencia.html",
        estado=estado,
        mensaje=mensaje or MENSAJES_POR_DEFECTO["suspendido"],
        actualizado=actualizado,
        system_name=system_name,
    )

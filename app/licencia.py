"""
Interruptor de licencia / control remoto para el sistema NovaSysT.

Estados posibles guardados en company_settings.licencia_estado:
- activo        : funcionamiento normal.
- solo_lectura  : se permite consultar/exportar (GET), pero se bloquean
                  todas las escrituras (POST/PUT/PATCH/DELETE).
- suspendido    : se bloquea todo el sistema; solo quedan disponibles el
                  aviso de suspension, el login/logout y los endpoints de
                  integracion con el Panel Maestro.

El estado solo cambia cuando el Panel Maestro llama a POST /api/control
(protegido con CONTROL_TOKEN) o cuando se ejecuta el comando correspondiente.
"""
from flask import (current_app, flash, g, jsonify, redirect, request,
                   url_for)

from app.extensions import db
from app.models import CompanySetting

ESTADOS_LICENCIA = ("activo", "solo_lectura", "suspendido")
METODOS_SEGUROS = ("GET", "HEAD", "OPTIONS")

# Endpoints que siguen disponibles aunque el sistema este suspendido.
ENDPOINTS_PERMITIDOS = {
    "static",
    "auth.login",
    "auth.logout",
    "control.api_control",
    "control.aviso",
    "metricas.api_metricas",
}

MENSAJE_SOLO_LECTURA = (
    "El sistema está en modo solo lectura. Puedes consultar información, "
    "pero no guardar cambios ni emitir nuevas ventas."
)


def estado_licencia():
    """Devuelve (estado, mensaje) usando cache por peticion."""
    if "licencia_estado" in g:
        return g.licencia_estado, g.get("licencia_mensaje")
    estado, mensaje = "activo", None
    try:
        cfg = CompanySetting.actual()
        if cfg:
            valor = (cfg.licencia_estado or "activo").strip().lower()
            if valor in ESTADOS_LICENCIA:
                estado = valor
            mensaje = cfg.licencia_mensaje
    except Exception:  # noqa: BLE001
        # Ante cualquier problema de BD no se debe bloquear el sistema.
        db.session.rollback()
        estado, mensaje = "activo", None
    g.licencia_estado = estado
    g.licencia_mensaje = mensaje
    return estado, mensaje


def _respuesta_json_error(mensaje, extra=None):
    datos = {"error": mensaje}
    if extra:
        datos.update(extra)
    respuesta = jsonify(datos)
    respuesta.status_code = 403
    respuesta.headers["Cache-Control"] = "no-store"
    return respuesta


def init_licencia(app):
    """Registra el filtro before_request y las variables de plantilla."""

    @app.before_request
    def _aplicar_licencia():
        endpoint = (request.endpoint or "")
        if endpoint in ENDPOINTS_PERMITIDOS or endpoint.startswith("static"):
            return None

        estado, mensaje = estado_licencia()

        if estado == "suspendido":
            texto = mensaje or "Sistema suspendido. Contacta a NovaSysT para regularizar tu suscripción."
            if request.path.startswith("/api/") or request.is_json:
                return _respuesta_json_error(texto, {"estado": "suspendido"})
            return redirect(url_for("control.aviso"))

        if estado == "solo_lectura" and request.method not in METODOS_SEGUROS:
            texto = mensaje or MENSAJE_SOLO_LECTURA
            if request.path.startswith("/api/") or request.is_json:
                return _respuesta_json_error(texto, {"estado": "solo_lectura"})
            flash(texto, "warning")
            destino = request.referrer
            if destino and destino.startswith(request.host_url):
                return redirect(destino)
            if endpoint:
                return redirect(url_for("main.dashboard"))
            return redirect(request.path)

        return None

    @app.context_processor
    def _inyectar_licencia():
        try:
            estado, mensaje = estado_licencia()
        except Exception:  # noqa: BLE001
            estado, mensaje = "activo", None
        return {
            "licencia_modo": estado,
            "licencia_mensaje": mensaje,
        }

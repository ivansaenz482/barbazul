"""
Endpoint de metricas para el Panel Maestro NovaSysT.

Cada instalacion de cliente expone GET /api/metricas protegido con un token
unico (variable de entorno METRICAS_TOKEN). El Panel Maestro consulta este
endpoint periodicamente para mostrar el estado del sistema sin acceder a la
base de datos del cliente.
"""
import hmac
import os
from datetime import date, datetime, time
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import func

from app.extensions import db
from app.models import AuditLog, CompanySetting, Product, Sale, SriConfig, User

metricas_bp = Blueprint("metricas", __name__)


def _autorizado():
    """Devuelve True/False, o None si el endpoint no esta configurado."""
    esperado = (current_app.config.get("METRICAS_TOKEN") or "").strip()
    if not esperado:
        return None
    recibido = (request.headers.get("X-Metricas-Token") or "").strip()
    if not recibido:
        auth = request.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            recibido = auth[7:].strip()
    return hmac.compare_digest(recibido, esperado)


def _datos_certificado():
    """Lee el certificado .p12 configurado (sin exponer clave ni contraseña)."""
    cert_vence = None
    cert_estado = "sin_certificado"
    sri_ambiente = None
    sri_configurado = False
    try:
        cfg = SriConfig.actual()
    except Exception:
        cfg = None
    if not cfg:
        return cert_vence, cert_estado, sri_ambiente, sri_configurado

    sri_configurado = bool(cfg.ruc and cfg.razon_social and cfg.cert_path)
    sri_ambiente = "Producción" if str(cfg.ambiente) == "2" else "Pruebas"
    if not cfg.cert_path:
        return cert_vence, cert_estado, sri_ambiente, sri_configurado

    ruta = cfg.cert_path
    if not os.path.isabs(ruta):
        ruta = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ruta))
    if not os.path.isfile(ruta):
        return cert_vence, "archivo_no_encontrado", sri_ambiente, sri_configurado

    try:
        from cryptography.hazmat.primitives.serialization import pkcs12
        with open(ruta, "rb") as archivo:
            p12 = archivo.read()
        password = (cfg.cert_password or "").encode("utf-8")
        _clave, cert, _extras = pkcs12.load_key_and_certificates(p12, password)
        if cert is None:
            return cert_vence, "error_lectura", sri_ambiente, sri_configurado
        vence = cert.not_valid_after_utc.date()
        cert_vence = vence.isoformat()
        dias = (vence - date.today()).days
        if dias < 0:
            cert_estado = "vencido"
        elif dias <= 30:
            cert_estado = "por_vencer"
        else:
            cert_estado = "vigente"
    except Exception:
        cert_estado = "error_password"

    return cert_vence, cert_estado, sri_ambiente, sri_configurado


def _ultimo_respaldo():
    try:
        from app.backup_utils import _backup_folder
        folder = _backup_folder()
        if not folder or not os.path.isdir(folder):
            return None
        archivos = [p for p in Path(folder).glob("*") if p.is_file()]
        if not archivos:
            return None
        ultimo = max(archivos, key=lambda p: p.stat().st_mtime)
        return datetime.fromtimestamp(ultimo.stat().st_mtime).date().isoformat()
    except Exception:
        return None


@metricas_bp.route("/api/metricas", methods=["GET"])
def api_metricas():
    estado_token = _autorizado()
    if estado_token is None:
        return jsonify({
            "error": "Métricas no configuradas. Define METRICAS_TOKEN en este sistema."
        }), 503
    if not estado_token:
        return jsonify({"error": "Token de métricas inválido o ausente."}), 401

    ahora = datetime.now()
    inicio_mes = datetime.combine(ahora.date().replace(day=1), time.min)

    def _resumen_ventas(tipo_documento):
        fila = db.session.query(
            func.count(Sale.sale_id),
            func.coalesce(func.sum(Sale.total_amount), 0),
        ).filter(
            Sale.sale_date >= inicio_mes,
            Sale.document_type == tipo_documento,
            Sale.liquidada == True,  # noqa: E712
        ).one()
        return int(fila[0] or 0), round(float(fila[1] or 0), 2)

    facturas_mes, ventas_facturas = _resumen_ventas("factura")
    notas_venta_mes, ventas_notas = _resumen_ventas("nota_venta_autorizada")
    ventas_mes = round(ventas_facturas + ventas_notas, 2)

    usuarios_activos = User.query.filter_by(active=True).count()
    productos_total = Product.query.filter_by(active=True).count()
    stock_bajo = Product.query.filter(
        Product.active == True,  # noqa: E712
        (func.coalesce(Product.current_stock, 0) + func.coalesce(Product.stock_matriz, 0))
        <= func.coalesce(Product.min_stock, 0),
    ).count()

    ultimo_login = (
        AuditLog.query.filter(AuditLog.accion == "login")
        .order_by(AuditLog.created_at.desc()).first()
    )
    ultimo_acceso = None
    if ultimo_login and ultimo_login.created_at:
        ultimo_acceso = ultimo_login.created_at.isoformat(timespec="seconds")

    cert_vence, cert_estado, sri_ambiente, sri_configurado = _datos_certificado()
    ultimo_respaldo = _ultimo_respaldo()

    cfg_sri = None
    try:
        cfg_sri = SriConfig.actual()
    except Exception:
        pass
    company = None
    try:
        company = CompanySetting.actual()
    except Exception:
        pass

    empresa = {
        "nombre": (cfg_sri.razon_social if cfg_sri and cfg_sri.razon_social
                   else current_app.config.get("EMPRESA_NOMBRE", "")),
        "nombre_comercial": (cfg_sri.nombre_comercial if cfg_sri and cfg_sri.nombre_comercial
                             else current_app.config.get("EMPRESA_NOMBRE_COMERCIAL", "")),
        "ruc": (cfg_sri.ruc if cfg_sri and cfg_sri.ruc
                else current_app.config.get("EMPRESA_RUC", "")),
    }

    respuesta = jsonify({
        "estado": "ok",
        "generado_en": ahora.isoformat(timespec="seconds"),
        "version": current_app.config.get("APP_VERSION", "2026.12"),
        "sistema": (company.system_name if company and company.system_name else "NovaSysT"),
        "empresa": empresa,
        "usuarios_activos": usuarios_activos,
        "ventas_mes": ventas_mes,
        "ventas_facturas_mes": ventas_facturas,
        "ventas_notas_mes": ventas_notas,
        "facturas_mes": facturas_mes,
        "notas_venta_mes": notas_venta_mes,
        "productos_total": productos_total,
        "productos_stock_bajo": stock_bajo,
        "ultimo_acceso": ultimo_acceso,
        "sri_configurado": sri_configurado,
        "sri_ambiente": sri_ambiente,
        "certificado_sri_vence": cert_vence,
        "certificado_estado": cert_estado,
        "ultimo_respaldo": ultimo_respaldo,
    })
    respuesta.headers["Cache-Control"] = "no-store"
    return respuesta

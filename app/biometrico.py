"""Utilidades para el lector de huellas (plantillas cifradas y API del puente)."""
import base64
import hashlib
import hmac
import re
import secrets
from datetime import datetime
from functools import wraps

from flask import current_app, g, jsonify, request

from app.extensions import db

# Las plantillas del SDK suelen viajar como base64 o hexadecimal.
_PATRON_PLANTILLA = re.compile(r"^[A-Za-z0-9+/=_\-\s]+$")
_MAX_PLANTILLA = 40000


def normalizar_plantilla(valor):
    """Valida y normaliza la plantilla recibida del lector. Devuelve texto o None."""
    if valor is None:
        return None
    if isinstance(valor, (bytes, bytearray)):
        valor = base64.b64encode(bytes(valor)).decode("ascii")
    if not isinstance(valor, str):
        return None
    texto = re.sub(r"\s+", "", valor.strip())
    if len(texto) < 16 or len(texto) > _MAX_PLANTILLA:
        return None
    if not _PATRON_PLANTILLA.match(texto):
        return None
    return texto


def hash_plantilla(texto):
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def hash_token(token):
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def generar_token_dispositivo():
    return "nvsbio_" + secrets.token_urlsafe(32)


def _fernet():
    from cryptography.fernet import Fernet
    secreto = (current_app.config.get("BIOMETRIC_KEY")
               or current_app.config.get("SECRET_KEY") or "")
    clave = base64.urlsafe_b64encode(hashlib.sha256(str(secreto).encode("utf-8")).digest())
    return Fernet(clave)


def cifrar_plantilla(texto):
    return _fernet().encrypt(texto.encode("utf-8")).decode("ascii")


def descifrar_plantilla(token):
    return _fernet().decrypt(token.encode("ascii")).decode("utf-8")


def ip_cliente():
    return ((request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
             or request.remote_addr or "")[:45])


def token_desde_request():
    token = (request.headers.get("X-Device-Key") or "").strip()
    if not token:
        auth = (request.headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
    return token


def autenticar_dispositivo():
    """Valida la clave del lector y actualiza su ultima conexion."""
    from app.models.biometrico import BiometricDevice
    token = token_desde_request()
    if not token:
        return None
    digest = hash_token(token)
    device = BiometricDevice.query.filter_by(key_hash=digest, active=True).first()
    if not device or not hmac.compare_digest(device.key_hash, digest):
        return None
    device.last_seen_at = datetime.now()
    device.last_ip = ip_cliente() or None
    try:
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
    return device


def dispositivo_requerido(fn):
    """Protege endpoints usados por el programa puente local."""
    @wraps(fn)
    def wrapped(*args, **kwargs):
        device = autenticar_dispositivo()
        if not device:
            return jsonify({"ok": False, "error": "Dispositivo no autorizado."}), 401
        g.biometric_device = device
        return fn(*args, **kwargs)
    return wrapped


def etiqueta_origen(source):
    return {"qr": "QR", "huella": "Huella"}.get((source or "").lower(), "Manual")

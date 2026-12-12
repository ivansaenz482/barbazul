"""
Lectura automática del correo para recibir facturas XML de proveedores.

Se conecta por IMAP (solo lectura) y guarda las facturas nuevas en la tabla
`facturas_recibidas` como pendientes de revisión. El usuario decide cuáles
importar; nada se carga al inventario automáticamente.

Se usa una contraseña de aplicación del correo, nunca la clave principal.
"""
import email
import imaplib
import json
import os
from datetime import date, datetime, timedelta
from email.header import decode_header

from flask import current_app

from app.extensions import db
from app.models import FacturaRecibida, PurchaseInvoice

MAX_ADJUNTO = 8 * 1024 * 1024


class CorreoError(Exception):
    pass


def configurado():
    return all([
        current_app.config.get("IMAP_HOST"),
        current_app.config.get("IMAP_USER"),
        current_app.config.get("IMAP_PASSWORD"),
    ])


def _decodificar(valor):
    texto = ""
    for parte, codificacion in decode_header(valor or ""):
        if isinstance(parte, bytes):
            try:
                texto += parte.decode(codificacion or "utf-8", errors="replace")
            except LookupError:
                texto += parte.decode("utf-8", errors="replace")
        else:
            texto += parte
    return texto


def _ya_existe(clave):
    if FacturaRecibida.query.filter_by(clave=clave).first():
        return True
    return bool(PurchaseInvoice.query.filter_by(sri_clave_acceso=clave).first())


def _guardar(factura, adjunto):
    datos = dict(factura)
    registro = FacturaRecibida(
        origen="email",
        clave=factura["clave"],
        proveedor=factura["proveedor"],
        ruc=factura["ruc"],
        numero=factura["numero"],
        fecha=datetime.strptime(factura["fecha"], "%Y-%m-%d").date(),
        subtotal=factura["subtotal"],
        iva=factura["iva"],
        total=factura["total"],
        datos=json.dumps(datos, ensure_ascii=False),
        adjunto=adjunto[:200],
        estado="pendiente",
    )
    db.session.add(registro)
    db.session.flush()
    return registro


def escanear():
    """Revisa el correo y guarda las facturas nuevas. Devuelve un resumen."""
    if not configurado():
        raise CorreoError("Falta configurar IMAP_HOST, IMAP_USER e IMAP_PASSWORD.")

    config = current_app.config
    host = config["IMAP_HOST"]
    puerto = int(config.get("IMAP_PORT", 993))
    usuario = config["IMAP_USER"]
    clave = config["IMAP_PASSWORD"]
    carpeta = config.get("IMAP_FOLDER") or "INBOX"
    dias = max(1, min(int(config.get("IMAP_DIAS", 30)), 365))
    maximo = max(1, min(int(config.get("IMAP_MAX", 40)), 200))

    from app import sri_import

    resumen = {"correos": 0, "nuevos": 0, "repetidos": 0, "sin_xml": 0, "errores": []}

    try:
        if config.get("IMAP_SSL", True):
            conexion = imaplib.IMAP4_SSL(host, puerto)
        else:
            conexion = imaplib.IMAP4(host, puerto)
    except OSError as error:
        raise CorreoError(f"No se pudo conectar al correo: {error}") from error

    try:
        conexion.login(usuario, clave)
        estado, _ = conexion.select(carpeta)
        if estado != "OK":
            raise CorreoError(f"No se pudo abrir la carpeta '{carpeta}'.")

        desde = (date.today() - timedelta(days=dias)).strftime("%d-%b-%Y")
        estado, datos = conexion.search(None, f"(SINCE {desde})")
        if estado != "OK":
            raise CorreoError("El correo no permitió buscar mensajes.")

        ids = datos[0].split()[-maximo:]
        for numero in reversed(ids):
            estado, mensaje_data = conexion.fetch(numero, "(RFC822)")
            if estado != "OK" or not mensaje_data:
                continue
            mensaje = email.message_from_bytes(mensaje_data[0][1])
            resumen["correos"] += 1

            adjuntos = []
            for parte in mensaje.walk():
                if parte.get_content_maintype() == "multipart":
                    continue
                nombre = _decodificar(parte.get_filename() or "")
                if not nombre.lower().endswith((".xml", ".zip")):
                    continue
                contenido = parte.get_payload(decode=True)
                if not contenido or len(contenido) > MAX_ADJUNTO:
                    continue
                adjuntos.append((nombre, contenido))

            if not adjuntos:
                resumen["sin_xml"] += 1
                continue

            for nombre, contenido in adjuntos:
                facturas, errores, _ignorados = sri_import.parsear_archivos([(nombre, contenido)])
                resumen["errores"].extend(errores[:2])
                for factura in facturas:
                    if _ya_existe(factura["clave"]):
                        resumen["repetidos"] += 1
                        continue
                    _guardar(factura, nombre)
                    resumen["nuevos"] += 1

            if config.get("IMAP_MARCAR_LEIDO", True):
                try:
                    conexion.store(numero, "+FLAGS", "\\Seen")
                except imaplib.IMAP4.error:
                    pass

        db.session.commit()
        return resumen

    except imaplib.IMAP4.error as error:
        db.session.rollback()
        raise CorreoError(f"El correo rechazó la conexión: {error}") from error
    except OSError as error:
        db.session.rollback()
        raise CorreoError(f"Error de red con el correo: {error}") from error
    except Exception:
        db.session.rollback()
        raise
    finally:
        try:
            conexion.logout()
        except Exception:  # noqa: BLE001
            pass

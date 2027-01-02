import os
import re
import uuid
from datetime import datetime, date, timezone

from flask import (Blueprint, render_template, request, redirect, url_for, flash,
                   Response, current_app, send_file, abort)
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename

from app.extensions import db
from app.models import (Sale, SriConfig, PurchaseInvoice, Retencion, Supplier, Customer, User, Seller,
                        NotaCredito, NotaCreditoDetail, InventoryMovement)
from app.utils import role_required, resolver_ruta_upload, logo_emisor_url
from app.routes.sales import _sumar_stock_bodega, _restar_stock_bodega
from app.audit import registrar
from app.dinero import parsear_monto, redondear, como_float
from app.sri_utils import (generar_xml_factura, firmar_xml, generar_clave_acceso,
                           enviar_al_sri, consultar_autorizacion,
                           generar_xml_retencion, generar_xml_ats, dia_vencimiento,
                           generar_xml_nota_credito, secuencial_doc_sustento)

sri_bp = Blueprint("sri", __name__, url_prefix="/sri")


# =====================================================================
# CONFIGURACION DEL SRI
# =====================================================================

def _validar_certificado_p12(datos, password):
    """Carga un .p12/.pfx y devuelve el certificado si la clave y vigencia son validas."""
    from cryptography.hazmat.primitives.serialization import pkcs12

    clave, cert, _extras = pkcs12.load_key_and_certificates(
        datos, (password or "").encode("utf-8")
    )
    if clave is None or cert is None:
        raise ValueError("El archivo no contiene una clave privada y un certificado.")
    vence = cert.not_valid_after_utc
    if vence <= datetime.now(timezone.utc):
        raise ValueError(
            f"El certificado está vencido (venció el {vence.astimezone().strftime('%d/%m/%Y')})."
        )
    return cert


def _info_certificado(cfg, archivo_ok):
    """Devuelve datos publicos del certificado (titular, vencimiento y coincidencia de RUC)."""
    if not cfg or not archivo_ok or not cfg.cert_path:
        return None
    try:
        from cryptography.hazmat.primitives.serialization import pkcs12
        from cryptography.x509.oid import NameOID
        with open(cfg.cert_path, "rb") as entrada:
            datos = entrada.read()
        _clave, cert, _extras = pkcs12.load_key_and_certificates(
            datos, (cfg.cert_password or "").encode("utf-8")
        )
        if cert is None:
            return {"error": "El archivo no contiene un certificado legible."}
        ahora = datetime.now(timezone.utc)
        vence = cert.not_valid_after_utc
        dias = (vence - ahora).days
        titular = ""
        identificacion = ""
        for attr in cert.subject:
            valor = str(attr.value or "").strip()
            if attr.oid == NameOID.COMMON_NAME and valor and not titular:
                titular = valor
            if not identificacion:
                m = re.search(r"(?<!\d)(\d{13}|\d{10})(?!\d)", valor)
                if m:
                    identificacion = m.group(1)
        if not titular:
            cns = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
            if cns:
                titular = str(cns[0].value)
        coincide = None
        identificacion = re.sub(r"\D", "", identificacion or "")
        ruc_cfg = re.sub(r"\D", "", cfg.ruc or "")
        if identificacion and ruc_cfg:
            # En personas naturales el certificado suele traer la cédula (10 dígitos)
            # y el RUC configurado es cédula + 001 (13 dígitos).
            coincide = (
                identificacion == ruc_cfg
                or (len(identificacion) == 10 and len(ruc_cfg) == 13 and ruc_cfg[:10] == identificacion)
            )
        estado = "vencido" if dias < 0 else ("por_vencer" if dias <= 30 else "vigente")
        return {
            "titular": titular or "—",
            "identificacion": identificacion or "",
            "vence": vence.astimezone().strftime("%d/%m/%Y"),
            "dias": dias,
            "estado": estado,
            "coincide": coincide,
        }
    except Exception:  # noqa: BLE001
        return {"error": "No se pudo leer el certificado con la contraseña guardada."}


@sri_bp.route("/config", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def sri_config():
    emisores = SriConfig.query.order_by(SriConfig.es_predeterminado.desc(), SriConfig.id).all()

    if request.method == "POST":
        emisor_id = (request.form.get("emisor_id") or "").strip()
        cfg = SriConfig.query.get(int(emisor_id)) if emisor_id.isdigit() else None
        es_nuevo = cfg is None
        if es_nuevo:
            cfg = SriConfig(activo=True, es_predeterminado=(len(emisores) == 0), secuencial_sri=1)
            db.session.add(cfg)

        cfg.alias = request.form.get("alias", "").strip()[:80] or None
        cfg.ruc = request.form.get("ruc", "").strip() or None
        cfg.razon_social = request.form.get("razon_social", "").strip() or None
        cfg.nombre_comercial = request.form.get("nombre_comercial", "").strip() or None
        cfg.direccion_matriz = request.form.get("direccion_matriz", "").strip() or None
        cfg.establecimiento = (request.form.get("establecimiento", "001").strip() or "001")[:3]
        cfg.punto_emision = (request.form.get("punto_emision", "001").strip() or "001")[:3]
        cfg.telefono = request.form.get("telefono", "").strip() or None
        cfg.email = request.form.get("email", "").strip() or None
        cfg.regimen = request.form.get("regimen", "").strip() or None
        cfg.contribuyente_especial = request.form.get("contribuyente_especial", "").strip() or None
        # RUC del proveedor del sistema (opcional). Solo digitos; 13 digitos si se informa.
        ruc_prov = re.sub(r"\D", "", request.form.get("ruc_proveedor") or "")
        if not ruc_prov:
            cfg.ruc_proveedor = None
        elif len(ruc_prov) == 13:
            cfg.ruc_proveedor = ruc_prov
        else:
            flash("El RUC Proveedor debe tener 13 digitos; no se guardo ese campo.", "warning")
        cfg.obligado_contabilidad = request.form.get("obligado_contabilidad") == "on"
        # IVA fijo del sistema: siempre 15 % (no editable).
        cfg.iva_porcentaje = 15
        cfg.ambiente = request.form.get("ambiente", "1") if request.form.get("ambiente") in ("1", "2") else "1"
        sec_txt = (request.form.get("secuencial_sri") or "").strip()
        if sec_txt:
            try:
                cfg.secuencial_sri = max(1, int(sec_txt))
            except ValueError:
                pass
        elif es_nuevo:
            cfg.secuencial_sri = 1
        sec_nc_txt = (request.form.get("secuencial_nc_sri") or "").strip()
        if sec_nc_txt:
            try:
                cfg.secuencial_nc_sri = max(1, int(sec_nc_txt))
            except ValueError:
                pass
        elif es_nuevo:
            cfg.secuencial_nc_sri = 1
        if not cfg.alias:
            cfg.alias = (cfg.nombre_comercial or cfg.razon_social or "Emisor")[:80]
        cfg.activo = True
        if es_nuevo and not any(e.es_predeterminado for e in emisores):
            cfg.es_predeterminado = True

        # Certificado .p12 / .pfx: se valida la contraseña y la vigencia ANTES de guardar.
        pwd = request.form.get("cert_password", "").strip()
        archivo = request.files.get("certificado")
        if archivo and archivo.filename:
            if not archivo.filename.lower().endswith((".p12", ".pfx")):
                flash("El certificado debe ser un archivo .p12 o .pfx.", "danger")
            else:
                datos = archivo.read()
                pwd_cert = pwd or (cfg.cert_password or "")
                if not datos:
                    flash("El archivo del certificado está vacío.", "danger")
                elif not pwd_cert:
                    flash("Escribe la contraseña del certificado para poder validarlo.", "danger")
                else:
                    try:
                        cert = _validar_certificado_p12(datos, pwd_cert)
                    except ValueError as exc:
                        msg = str(exc)
                        if "password" in msg.lower() or "pkcs12" in msg.lower():
                            flash(
                                "No se pudo cargar el certificado: la contraseña es incorrecta "
                                "o el archivo .p12 no es válido.",
                                "danger",
                            )
                        else:
                            flash(f"Certificado no válido: {msg[:180]}", "danger")
                    except Exception:  # noqa: BLE001
                        flash(
                            "No se pudo leer el certificado .p12. Verifica que sea el archivo "
                            "correcto y que la librería de firma esté instalada.",
                            "danger",
                        )
                    else:
                        try:
                            os.makedirs(current_app.config["SRI_CERT_FOLDER"], exist_ok=True)
                            nombre = f"cert_{uuid.uuid4().hex}_{secure_filename(archivo.filename)}"
                            ruta = os.path.join(current_app.config["SRI_CERT_FOLDER"], nombre)
                            with open(ruta, "wb") as salida:
                                salida.write(datos)
                        except OSError as exc:  # noqa: BLE001
                            flash(f"No se pudo guardar el certificado en el servidor: {exc}", "danger")
                        else:
                            if cfg.cert_path and cfg.cert_path != ruta and os.path.exists(cfg.cert_path):
                                try:
                                    os.remove(cfg.cert_path)
                                except OSError:
                                    pass
                            cfg.cert_path = ruta
                            cfg.cert_password = pwd_cert
                            vence = cert.not_valid_after_utc
                            flash(
                                "Certificado validado y cargado. Vence el "
                                f"{vence.astimezone().strftime('%d/%m/%Y')}.",
                                "success",
                            )
                            dias = (vence.date() - date.today()).days
                            if dias <= 30:
                                flash(f"Atención: el certificado vence en {dias} día(s).", "warning")
        elif pwd:
            if cfg.cert_path and os.path.exists(cfg.cert_path):
                try:
                    with open(cfg.cert_path, "rb") as entrada:
                        datos_actuales = entrada.read()
                    _validar_certificado_p12(datos_actuales, pwd)
                except Exception:  # noqa: BLE001
                    flash(
                        "No se cambió la contraseña: no coincide con el certificado ya cargado.",
                        "danger",
                    )
                else:
                    cfg.cert_password = pwd
            else:
                flash(
                    "La contraseña se guardará cuando subas el archivo .p12 del certificado.",
                    "info",
                )

        # Logo propio del emisor / RUC (para recibo de Caja y documentos impresos)
        logo_file = request.files.get("logo_emisor")
        if request.form.get("quitar_logo_emisor") == "on" and cfg.logo_path:
            ruta_logo_vieja = resolver_ruta_upload(cfg.logo_path, current_app.config["LOGO_FOLDER"])
            if ruta_logo_vieja and os.path.exists(ruta_logo_vieja):
                try:
                    os.remove(ruta_logo_vieja)
                except OSError:
                    pass
            cfg.logo_path = None
        if logo_file and logo_file.filename:
            ext_logo = logo_file.filename.rsplit(".", 1)[-1].lower() if "." in logo_file.filename else ""
            if ext_logo not in ("png", "jpg", "jpeg", "webp", "gif"):
                flash("El logo debe ser una imagen PNG, JPG, WEBP o GIF.", "danger")
            else:
                try:
                    os.makedirs(current_app.config["LOGO_FOLDER"], exist_ok=True)
                    nombre_logo = f"emisor_{uuid.uuid4().hex}_{secure_filename(logo_file.filename)}"
                    ruta_logo = os.path.join(current_app.config["LOGO_FOLDER"], nombre_logo)
                    logo_file.save(ruta_logo)
                except OSError as exc:
                    flash(f"No se pudo guardar el logo del emisor: {exc}", "danger")
                else:
                    ruta_logo_anterior = (resolver_ruta_upload(cfg.logo_path, current_app.config["LOGO_FOLDER"])
                                          if cfg.logo_path else None)
                    if ruta_logo_anterior and os.path.exists(ruta_logo_anterior):
                        try:
                            os.remove(ruta_logo_anterior)
                        except OSError:
                            pass
                    cfg.logo_path = ruta_logo
                    flash("Logo del emisor guardado.", "success")

        db.session.commit()
        flash(f"Configuración SRI guardada para {cfg.alias or cfg.ruc}.", "success")
        return redirect(url_for("sri.sri_config", emisor_id=cfg.id))

    if request.args.get("nuevo") == "1":
        cfg = None
    else:
        emisor_id = (request.args.get("emisor_id") or "").strip()
        cfg = SriConfig.query.get(int(emisor_id)) if emisor_id.isdigit() else SriConfig.actual()
    cert_archivo_ok = bool(cfg and cfg.cert_path and os.path.isfile(cfg.cert_path))
    cert_info = _info_certificado(cfg, cert_archivo_ok)
    emisor_logo_disponible = bool(
        cfg and cfg.logo_path
        and resolver_ruta_upload(cfg.logo_path, current_app.config["LOGO_FOLDER"])
    )
    return render_template("sri_config.html", cfg=cfg, emisores=emisores,
                           cert_archivo_ok=cert_archivo_ok, cert_info=cert_info,
                           emisor_logo_disponible=emisor_logo_disponible,
                           es_nuevo=(cfg is None))


@sri_bp.route("/config/<int:emisor_id>/logo")
@login_required
def sri_config_logo(emisor_id):
    """Sirve el logo propio del emisor/RUC para recibo y documentos."""
    cfg = SriConfig.query.get_or_404(emisor_id)
    ruta = resolver_ruta_upload(cfg.logo_path, current_app.config["LOGO_FOLDER"]) if cfg.logo_path else None
    if not ruta:
        abort(404)
    return send_file(ruta)


@sri_bp.route("/config/<int:emisor_id>/predeterminar", methods=["POST"])
@login_required
@role_required("administrador")
def sri_config_predeterminar(emisor_id):
    cfg = SriConfig.query.get_or_404(emisor_id)
    for e in SriConfig.query.all():
        e.es_predeterminado = (e.id == cfg.id)
        if e.id == cfg.id:
            e.activo = True
    db.session.commit()
    flash(f"Emisor «{cfg.alias or cfg.razon_social or cfg.ruc}» marcado como predeterminado.", "success")
    return redirect(url_for("sri.sri_config", emisor_id=cfg.id))


def _config_para_venta(sale):
    """Emisor con el que se emitio la venta (o el predeterminado si no tiene)."""
    if sale is not None and getattr(sale, "sri_emisor_id", None):
        cfg = SriConfig.query.get(sale.sri_emisor_id)
        if cfg:
            return cfg
    return SriConfig.actual()


def _secuencial_desde_clave(clave):
    """Extrae el secuencial (posiciones 31-39) de una clave de acceso SRI."""
    try:
        texto = str(clave or "")
        if len(texto) >= 39:
            return int(texto[30:39])
    except (TypeError, ValueError):
        pass
    return None


# =====================================================================
# FACTURAS
# =====================================================================

@sri_bp.route("/facturas")
@login_required
@role_required("administrador")
def facturas_sri():
    estado = request.args.get("estado", "").strip()

    query = Sale.query.filter(Sale.document_type == "factura", Sale.liquidada == True)  # noqa: E712
    if estado in ("pendiente", "autorizada", "rechazada"):
        query = query.filter(Sale.sri_status == estado)

    facturas = query.order_by(Sale.sale_date.desc()).all()
    totales = {
        "todas": len(facturas),
        "pendiente": sum(1 for f in facturas if f.sri_status == "pendiente"),
        "autorizada": sum(1 for f in facturas if f.sri_status == "autorizada"),
        "rechazada": sum(1 for f in facturas if f.sri_status == "rechazada"),
    }
    cfg = SriConfig.actual()
    return render_template(
        "sri_facturas.html",
        facturas=facturas,
        selected_estado=estado,
        totales=totales,
        cfg=cfg,
    )


def _factura_xml_guardado(sale, cfg, regenerar=False):
    """
    Devuelve (clave, xml, error) para una factura.

    - Si ya existe sale.sri_xml y no se pide regenerar, se reutiliza tal cual
      (misma clave de acceso, mismo XML firmado).
    - Si la factura ya fue autorizada y no habia XML guardado (registros
      antiguos), se reconstruye con la MISMA clave autorizada.
    - Si hay certificado configurado y el XML no esta firmado, lo firma.
    """
    if sale.sri_xml and not regenerar:
        xml = sale.sri_xml
        clave = sale.sri_clave_acceso
        if "<ds:Signature" not in xml and cfg.cert_path:
            firmado, error = firmar_xml(xml, cfg)
            if firmado:
                xml = firmado
                sale.sri_xml = xml
                db.session.commit()
                return clave, xml, None
            return clave, xml, error
        return clave, xml, None

    clave_existente = None
    if sale.sri_status == "autorizada" and sale.sri_clave_acceso:
        clave_existente = sale.sri_clave_acceso

    # Secuencial propio del emisor (independiente del sale_id)
    secuencial = sale.sri_secuencial
    if not secuencial and clave_existente:
        secuencial = _secuencial_desde_clave(clave_existente)
    if not secuencial:
        try:
            siguiente = int(cfg.secuencial_sri or 1)
        except (TypeError, ValueError):
            siguiente = 1
        if siguiente < 1:
            siguiente = 1
        secuencial = siguiente
        cfg.secuencial_sri = siguiente + 1
    sale.sri_secuencial = int(secuencial)
    if not sale.sri_emisor_id and cfg.id:
        sale.sri_emisor_id = cfg.id
    clave, xml = generar_xml_factura(sale, cfg, secuencial=int(secuencial), clave=clave_existente)
    sale.sri_clave_acceso = clave

    error = None
    if cfg.cert_path:
        firmado, error = firmar_xml(xml, cfg)
        if firmado:
            xml = firmado
    sale.sri_xml = xml
    db.session.commit()
    return clave, xml, error


def _retencion_xml_guardado(ret, cfg, regenerar=False):
    """Devuelve (clave, xml, error) para una retencion, reutilizando el XML guardado."""
    if ret.sri_xml and not regenerar:
        xml = ret.sri_xml
        clave = ret.clave_acceso
        if "<ds:Signature" not in xml and cfg.cert_path:
            firmado, error = firmar_xml(xml, cfg)
            if firmado:
                xml = firmado
                ret.sri_xml = xml
                db.session.commit()
                return clave, xml, None
            return clave, xml, error
        return clave, xml, None

    clave_existente = None
    if ret.estado == "autorizada" and ret.clave_acceso:
        clave_existente = ret.clave_acceso
    clave, xml = generar_xml_retencion(ret, cfg, secuencial=ret.retencion_id, clave=clave_existente)
    ret.clave_acceso = clave

    error = None
    if cfg.cert_path:
        firmado, error = firmar_xml(xml, cfg)
        if firmado:
            xml = firmado
    ret.sri_xml = xml
    db.session.commit()
    return clave, xml, error


def _numero_comprobante(cfg, secuencial):
    if not cfg or not secuencial:
        return None
    return (f"{str(cfg.establecimiento or '001').zfill(3)}-"
            f"{str(cfg.punto_emision or '001').zfill(3)}-"
            f"{str(int(secuencial)).zfill(9)}")


def _preparar_secuencial_nc(nc, cfg):
    """Asigna emisor y secuencial propio de la nota de credito (por emisor)."""
    if not nc.sri_emisor_id and cfg and cfg.id:
        nc.sri_emisor_id = cfg.id
    if not nc.sri_secuencial:
        max_sec = (db.session.query(db.func.max(NotaCredito.sri_secuencial))
                   .filter(NotaCredito.sri_emisor_id == (cfg.id if cfg else None)).scalar() or 0)
        try:
            base_cfg = int(getattr(cfg, "secuencial_nc_sri", None) or 1)
        except (TypeError, ValueError):
            base_cfg = 1
        nc.sri_secuencial = max(base_cfg, int(max_sec) + 1, 1)
        if cfg:
            cfg.secuencial_nc_sri = nc.sri_secuencial + 1
    return int(nc.sri_secuencial)


def _nota_credito_xml_guardado(nc, cfg, regenerar=False):
    """Devuelve (clave, xml, error) para una nota de credito, reutilizando el XML guardado."""
    _preparar_secuencial_nc(nc, cfg)
    if nc.sri_xml and not regenerar:
        xml = nc.sri_xml
        clave = nc.sri_clave_acceso
        if "<ds:Signature" not in xml and cfg.cert_path:
            firmado, error = firmar_xml(xml, cfg)
            if firmado:
                xml = firmado
                nc.sri_xml = xml
                db.session.commit()
                return clave, xml, None
            db.session.commit()
            return clave, xml, error
        db.session.commit()
        return clave, xml, None

    clave_existente = None
    if nc.sri_status == "autorizada" and nc.sri_clave_acceso:
        clave_existente = nc.sri_clave_acceso
    try:
        clave, xml = generar_xml_nota_credito(
            nc, cfg, secuencial=int(nc.sri_secuencial), clave=clave_existente)
    except ValueError as exc:
        db.session.commit()
        return None, None, str(exc)
    nc.sri_clave_acceso = clave

    error = None
    if cfg.cert_path:
        firmado, error = firmar_xml(xml, cfg)
        if firmado:
            xml = firmado
    nc.sri_xml = xml
    db.session.commit()
    return clave, xml, error


@sri_bp.route("/facturas/<int:sale_id>/xml")
@login_required
@role_required("administrador")
def factura_xml(sale_id):
    """Descarga el XML del comprobante (si ya se genero, devuelve el mismo)."""
    sale = Sale.query.get_or_404(sale_id)
    if sale.document_type != "factura":
        flash("Solo las facturas generan XML del SRI.", "danger")
        return redirect(url_for("sri.facturas_sri"))

    cfg = _config_para_venta(sale)
    if not cfg or not cfg.ruc or not cfg.razon_social:
        flash("Primero configura los datos del SRI (RUC y razón social) en SRI → Configuración.", "danger")
        return redirect(url_for("sri.sri_config"))

    _clave, xml, error = _factura_xml_guardado(sale, cfg)
    if error:
        flash(error, "warning")

    if "<ds:Signature" not in xml:
        flash("El XML se generó SIN firmar (falta el certificado .p12 o las librerías de firma).", "info")

    nombre = f"factura_{sale.sale_id}.xml"
    ver_en_navegador = request.args.get("ver") == "1"
    disposicion = "inline" if ver_en_navegador else "attachment"
    return Response(xml, mimetype="application/xml",
                    headers={"Content-Disposition": f"{disposicion}; filename={nombre}"})


@sri_bp.route("/facturas/<int:sale_id>/autorizar", methods=["POST"])
@login_required
@role_required("administrador")
def factura_autorizar(sale_id):
    sale = Sale.query.get_or_404(sale_id)
    if sale.document_type != "factura":
        flash("Solo las facturas pueden autorizarse para el SRI.", "danger")
        return redirect(url_for("sri.facturas_sri"))

    clave = request.form.get("clave_acceso", "").strip() or sale.sri_clave_acceso
    if clave and clave != sale.sri_clave_acceso:
        sale.sri_xml = None
    sale.sri_status = "autorizada"
    sale.sri_clave_acceso = clave
    sale.sri_autorizado_at = datetime.now()
    sale.sri_autorizado_by = current_user.user_id
    db.session.commit()
    flash(f"Factura #{sale.sale_id} marcada como AUTORIZADA para el SRI.", "success")
    return redirect(url_for("sri.facturas_sri", estado=request.args.get("estado", "")))


@sri_bp.route("/facturas/<int:sale_id>/rechazar", methods=["POST"])
@login_required
@role_required("administrador")
def factura_rechazar(sale_id):
    sale = Sale.query.get_or_404(sale_id)
    sale.sri_status = "rechazada"
    sale.sri_autorizado_at = datetime.now()
    sale.sri_autorizado_by = current_user.user_id
    db.session.commit()
    flash(f"Factura #{sale.sale_id} marcada como RECHAZADA.", "warning")
    return redirect(url_for("sri.facturas_sri", estado=request.args.get("estado", "")))


@sri_bp.route("/facturas/<int:sale_id>/revertir", methods=["POST"])
@login_required
@role_required("administrador")
def factura_revertir(sale_id):
    sale = Sale.query.get_or_404(sale_id)
    if sale.sri_status == "autorizada":
        flash("No se puede revertir una factura AUTORIZADA por el SRI. "
              "Para corregirla, emite una nota de crédito.", "danger")
        return redirect(url_for("sri.facturas_sri"))
    sale.sri_status = "pendiente"
    sale.sri_clave_acceso = None
    sale.sri_xml = None
    sale.sri_secuencial = None
    sale.sri_enviado_at = None
    sale.sri_autorizado_at = None
    sale.sri_autorizado_by = None
    db.session.commit()
    flash(f"Factura #{sale.sale_id} vuelta a PENDIENTE de autorización.", "info")
    return redirect(url_for("sri.facturas_sri", estado=request.args.get("estado", "")))


@sri_bp.route("/facturas/<int:sale_id>/enviar", methods=["POST"])
@login_required
@role_required("administrador")
def factura_enviar(sale_id):
    """Firma (si hay certificado), envía al SRI y consulta la autorización."""
    sale = Sale.query.get_or_404(sale_id)
    if sale.document_type != "factura":
        flash("Solo las facturas se envían al SRI.", "danger")
        return redirect(url_for("sri.facturas_sri"))

    cfg = _config_para_venta(sale)
    if not cfg or not cfg.ruc or not cfg.razon_social:
        flash("Configura primero los datos del emisor en SRI → Configuración.", "danger")
        return redirect(url_for("sri.sri_config"))
    if not cfg.cert_path:
        flash("Para ENVIAR al SRI necesitas subir tu certificado digital (.p12). "
              "Mientras tanto, puedes generar el XML con el botón 'XML'.", "warning")
        return redirect(url_for("sri.sri_config"))

    if sale.sri_status == "autorizada":
        flash(f"La factura #{sale.sale_id} ya está AUTORIZADA por el SRI "
              f"(clave {sale.sri_clave_acceso}); no se reenvía.", "info")
        return redirect(url_for("sri.facturas_sri"))
    if sale.sri_status == "pendiente" and sale.sri_enviado_at:
        flash("Esta factura ya fue enviada al SRI. Usa el botón 'Consultar SRI' para revisar su autorización.", "info")
        return redirect(url_for("sri.facturas_sri"))

    # Si fue rechazada, se regenera (nueva clave). Si esta pendiente o es nueva y
    # ya tiene XML guardado, se reenvia exactamente el mismo comprobante.
    regenerar = sale.sri_status == "rechazada" or not sale.sri_xml
    clave, firmado, error = _factura_xml_guardado(sale, cfg, regenerar=regenerar)
    if error or "<ds:Signature" not in firmado:
        flash(error or "No se pudo firmar el XML de la factura.", "danger")
        return redirect(url_for("sri.facturas_sri"))

    estado, mensajes = enviar_al_sri(firmado, cfg)
    if estado == "RECIBIDA":
        sale.sri_enviado_at = datetime.now()
        estado_a, numero, fecha_a, mensajes_a = consultar_autorizacion(clave, cfg)
        if estado_a == "AUTORIZADO":
            sale.sri_status = "autorizada"
            sale.sri_autorizado_at = datetime.now()
            sale.sri_autorizado_by = current_user.user_id
            flash(f"✅ Factura #{sale.sale_id} AUTORIZADA por el SRI. N° {numero or ''}", "success")
        else:
            sale.sri_status = "pendiente"
            detalle = "; ".join([m for m in mensajes_a if m][:3])
            flash(f"Recibida por el SRI pero aún no autorizada. {detalle}", "warning")
    else:
        sale.sri_status = "rechazada"
        sale.sri_enviado_at = None
        detalle = "; ".join([m for m in mensajes if m][:3])
        flash(f"El SRI DEVOLVIÓ el comprobante: {detalle}", "danger")

    db.session.commit()
    return redirect(url_for("sri.facturas_sri"))


@sri_bp.route("/facturas/<int:sale_id>/consultar", methods=["POST"])
@login_required
@role_required("administrador")
def factura_consultar(sale_id):
    """Consulta al SRI el estado de una factura ya enviada, sin reenviarla."""
    sale = Sale.query.get_or_404(sale_id)
    if sale.document_type != "factura":
        flash("Solo las facturas se consultan en el SRI.", "danger")
        return redirect(url_for("sri.facturas_sri"))
    if sale.sri_status == "autorizada":
        flash(f"La factura #{sale.sale_id} ya estǭ AUTORIZADA por el SRI.", "info")
        return redirect(url_for("sri.facturas_sri"))
    if not sale.sri_clave_acceso:
        flash("Esta factura aún no tiene clave de acceso; primero debes enviarla al SRI.", "warning")
        return redirect(url_for("sri.facturas_sri"))
    cfg = _config_para_venta(sale)
    estado_a, numero, fecha_a, mensajes_a = consultar_autorizacion(sale.sri_clave_acceso, cfg)
    if estado_a == "AUTORIZADO":
        sale.sri_status = "autorizada"
        sale.sri_autorizado_at = datetime.now()
        sale.sri_autorizado_by = current_user.user_id
        db.session.commit()
        flash(f"Factura #{sale.sale_id} AUTORIZADA por el SRI. N° {numero or ''}", "success")
    else:
        detalle = "; ".join([m for m in mensajes_a if m][:3])
        if estado_a == "NO AUTORIZADO":
            flash(f"El SRI informa que la factura #{sale.sale_id} NO está autorizada. {detalle}", "warning")
        else:
            flash(f"La factura #{sale.sale_id} sigue pendiente en el SRI ({estado_a or 'sin respuesta'}). {detalle}", "warning")
    return redirect(url_for("sri.facturas_sri"))


@sri_bp.route("/facturas/<int:sale_id>/ride")
@login_required
@role_required("administrador")
def factura_ride(sale_id):
    """RIDE imprimible de la factura (con clave de acceso y código de barras)."""
    sale = Sale.query.get_or_404(sale_id)
    cfg = _config_para_venta(sale)
    iva = 15
    base = round(float(sale.total_amount or 0) / (1 + iva / 100.0), 2)
    secuencial = (sale.sri_secuencial or _secuencial_desde_clave(sale.sri_clave_acceso)
                  or sale.sale_id)
    return render_template("sri_ride.html", sale=sale, cfg=cfg, iva=iva,
                           secuencial=secuencial,
                           emisor_logo_url=logo_emisor_url(cfg),
                           base=base, valor_iva=round(float(sale.total_amount or 0) - base, 2))


# =====================================================================
# DECLARACIONES DE IMPUESTOS (IVA mensual - Formulario 104)
# =====================================================================

@sri_bp.route("/declaraciones")
@login_required
@role_required("administrador")
def declaraciones():
    try:
        anio = int(request.args.get("anio", date.today().year))
    except (TypeError, ValueError):
        anio = date.today().year

    cfg = SriConfig.actual()
    iva_pct = 15
    factor = 1 + iva_pct / 100.0

    meses = []
    for m in range(1, 13):
        inicio = datetime(anio, m, 1)
        fin = datetime(anio + 1, 1, 1) if m == 12 else datetime(anio, m + 1, 1)

        ventas = Sale.query.filter(Sale.liquidada == True,  # noqa: E712
                                   Sale.sale_date >= inicio, Sale.sale_date < fin).all()
        total_ventas = sum(float(s.total_amount or 0) for s in ventas)
        ncs = NotaCredito.query.filter(NotaCredito.fecha >= inicio.date(),
                                       NotaCredito.fecha < fin.date()).all()
        nc_total = sum(float(n.total or 0) for n in ncs)
        nc_iva = sum(float(n.valor_iva or 0) for n in ncs)
        ventas_netas = total_ventas - nc_total
        base_ventas = round(ventas_netas / factor, 2)
        iva_ventas = round(ventas_netas - base_ventas, 2)
        facturas = sum(1 for s in ventas if s.document_type == "factura")
        otras = len(ventas) - facturas

        compras = PurchaseInvoice.query.filter(PurchaseInvoice.invoice_date >= inicio.date(),
                                               PurchaseInvoice.invoice_date < fin.date()).all()
        total_compras = sum(float(p.total_amount or 0) for p in compras)
        base_compras = round(total_compras / factor, 2)
        iva_compras = round(total_compras - base_compras, 2)

        ret_rec = Retencion.query.filter(Retencion.tipo == "recibida",
                                         Retencion.fecha >= inicio.date(), Retencion.fecha < fin.date()).all()
        ret_emit = Retencion.query.filter(Retencion.tipo == "emitida",
                                          Retencion.fecha >= inicio.date(), Retencion.fecha < fin.date()).all()
        ret_iva_rec = round(sum(float(r.valor_iva_retenido or 0) for r in ret_rec), 2)
        ret_iva_emit = round(sum(float(r.valor_iva_retenido or 0) for r in ret_emit), 2)

        meses.append({
            "mes": m,
            "nombre": ["", "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio",
                       "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"][m],
            "num_ventas": len(ventas),
            "facturas": facturas,
            "otras": otras,
            "total_ventas": total_ventas,
            "nc_total": nc_total,
            "base_ventas": base_ventas,
            "iva_ventas": iva_ventas,
            "total_compras": total_compras,
            "base_compras": base_compras,
            "iva_compras": iva_compras,
            "ret_iva_rec": ret_iva_rec,
            "ret_iva_emit": ret_iva_emit,
            "iva_pagar": round(iva_ventas - iva_compras - ret_iva_rec, 2),
        })

    totales = {
        "ventas": sum(x["total_ventas"] for x in meses),
        "iva_ventas": sum(x["iva_ventas"] for x in meses),
        "compras": sum(x["total_compras"] for x in meses),
        "iva_compras": sum(x["iva_compras"] for x in meses),
        "ret_iva_rec": sum(x["ret_iva_rec"] for x in meses),
        "ret_iva_emit": sum(x["ret_iva_emit"] for x in meses),
        "iva_pagar": sum(x["iva_pagar"] for x in meses),
    }

    return render_template("sri_declaraciones.html", meses=meses, anio=anio,
                           iva_pct=iva_pct, cfg=cfg, totales=totales,
                           generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"))


@sri_bp.route("/sin-factura")
@login_required
@role_required("administrador")
def sin_factura():
    """Comprobantes que NO son factura (notas de venta/pedido) para revisar declaraciones."""
    try:
        anio = int(request.args.get("anio", date.today().year))
        mes = int(request.args.get("mes", date.today().month))
    except (TypeError, ValueError):
        anio, mes = date.today().year, date.today().month
    mes = max(1, min(12, mes))

    inicio = datetime(anio, mes, 1)
    fin = datetime(anio + 1, 1, 1) if mes == 12 else datetime(anio, mes + 1, 1)
    ventas = (Sale.query
              .filter(Sale.liquidada == True,  # noqa: E712
                      Sale.document_type != "factura",
                      Sale.sale_date >= inicio, Sale.sale_date < fin)
              .order_by(Sale.sale_date).all())
    total = sum(float(s.total_amount or 0) for s in ventas)
    return render_template("sri_sin_factura.html", ventas=ventas, total=total,
                           anio=anio, mes=mes)


# =====================================================================
# RETENCIONES (comprobante de retencion, codDoc 07)
# =====================================================================

@sri_bp.route("/retenciones")
@login_required
@role_required("administrador")
def retenciones():
    tipo = request.args.get("tipo", "").strip()
    query = Retencion.query
    if tipo in ("emitida", "recibida"):
        query = query.filter(Retencion.tipo == tipo)
    rets = query.order_by(Retencion.fecha.desc(), Retencion.retencion_id.desc()).limit(300).all()
    total = sum(float(r.total_retenido or 0) for r in rets)
    return render_template("retenciones_list.html", retenciones=rets, tipo=tipo, total=total,
                           suppliers=Supplier.query.order_by(Supplier.name).all(),
                           customers=Customer.query.filter_by(active=True).order_by(Customer.full_name).all(),
                           today=date.today().isoformat())


@sri_bp.route("/retenciones/nueva", methods=["POST"])
@login_required
@role_required("administrador")
def retencion_nueva():
    tipo = request.form.get("tipo", "emitida")
    if tipo not in ("emitida", "recibida"):
        tipo = "emitida"
    try:
        fecha = datetime.strptime(request.form.get("fecha", ""), "%Y-%m-%d").date()
    except (ValueError, TypeError):
        fecha = date.today()

    def _f(campo):
        try:
            return round(float(request.form.get(campo) or 0), 2)
        except (TypeError, ValueError):
            return 0.0

    base = _f("base_imponible")
    p_iva = _f("porcentaje_iva")
    p_renta = _f("porcentaje_renta")
    v_iva = round(base * p_iva / 100.0, 2)
    v_renta = round(base * p_renta / 100.0, 2)

    supplier_id = request.form.get("supplier_id") or None
    customer_id = request.form.get("customer_id") or None

    ret = Retencion(
        tipo=tipo, fecha=fecha,
        periodo_fiscal=request.form.get("periodo_fiscal", "").strip() or fecha.strftime("%m/%Y"),
        supplier_id=int(supplier_id) if (tipo == "emitida" and supplier_id) else None,
        customer_id=int(customer_id) if (tipo == "recibida" and customer_id) else None,
        base_imponible=base, porcentaje_iva=p_iva, valor_iva_retenido=v_iva,
        porcentaje_renta=p_renta, valor_renta_retenido=v_renta,
        total_retenido=round(v_iva + v_renta, 2),
        codigo_renta=request.form.get("codigo_renta", "").strip() or None,
        observaciones=request.form.get("observaciones", "").strip() or None,
        ambiente=(SriConfig.actual().ambiente if SriConfig.actual() else "1"),
        created_by=current_user.user_id,
    )
    if not ret.numero:
        ret.numero = f"{fecha.strftime('%Y%m%d')}-{tipo[:3].upper()}"
    db.session.add(ret)
    db.session.commit()
    flash(f"Retención #{ret.retencion_id} registrada (total retenido ${ret.total_retenido}).", "success")
    return redirect(url_for("sri.retenciones"))


@sri_bp.route("/retenciones/<int:ret_id>/ride")
@login_required
@role_required("administrador")
def retencion_ride(ret_id):
    ret = Retencion.query.get_or_404(ret_id)
    cfg = SriConfig.actual()
    return render_template("retencion_ride.html", ret=ret, cfg=cfg)


@sri_bp.route("/retenciones/<int:ret_id>/xml")
@login_required
@role_required("administrador")
def retencion_xml(ret_id):
    ret = Retencion.query.get_or_404(ret_id)
    cfg = SriConfig.actual()
    if not cfg or not cfg.ruc or not cfg.razon_social:
        flash("Configura primero los datos del SRI.", "danger")
        return redirect(url_for("sri.sri_config"))
    _clave, xml, error = _retencion_xml_guardado(ret, cfg)
    if error:
        flash(error, "warning")
    return Response(xml, mimetype="application/xml",
                    headers={"Content-Disposition": f"attachment; filename=retencion_{ret.retencion_id}.xml"})


@sri_bp.route("/retenciones/<int:ret_id>/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def retencion_eliminar(ret_id):
    ret = Retencion.query.get_or_404(ret_id)
    db.session.delete(ret)
    db.session.commit()
    flash("Retención eliminada.", "info")
    return redirect(url_for("sri.retenciones"))


@sri_bp.route("/retenciones/<int:ret_id>/enviar", methods=["POST"])
@login_required
@role_required("administrador")
def retencion_enviar(ret_id):
    """Firma y envía el comprobante de retención al SRI, y consulta la autorización."""
    ret = Retencion.query.get_or_404(ret_id)
    cfg = SriConfig.actual()
    if not cfg or not cfg.ruc or not cfg.razon_social:
        flash("Configura primero los datos del emisor en SRI → Configuración.", "danger")
        return redirect(url_for("sri.sri_config"))
    if not cfg.cert_path:
        flash("Para ENVIAR necesitas subir tu certificado digital (.p12). Mientras tanto, genera el XML.", "warning")
        return redirect(url_for("sri.sri_config"))

    if ret.estado == "autorizada":
        flash(f"La retención #{ret.retencion_id} ya está AUTORIZADA por el SRI; no se reenvía.", "info")
        return redirect(url_for("sri.retenciones"))

    clave, firmado, error = _retencion_xml_guardado(ret, cfg, regenerar=not ret.sri_xml)
    if error or "<ds:Signature" not in firmado:
        flash(error or "No se pudo firmar el XML de la retención.", "danger")
        return redirect(url_for("sri.retenciones"))

    estado, mensajes = enviar_al_sri(firmado, cfg)
    if estado == "RECIBIDA":
        estado_a, numero, fecha_a, mensajes_a = consultar_autorizacion(clave, cfg)
        if estado_a == "AUTORIZADO":
            ret.estado = "autorizada"
            flash(f"✅ Retención #{ret.retencion_id} AUTORIZADA por el SRI.", "success")
        else:
            ret.estado = "borrador"
            flash(f"Recibida por el SRI pero aún no autorizada. {'; '.join([m for m in mensajes_a if m][:3])}", "warning")
    else:
        ret.estado = "borrador"
        # Rechazada: el siguiente intento generara un XML/clave nuevos.
        ret.sri_xml = None
        ret.clave_acceso = None
        flash(f"El SRI DEVOLVIÓ la retención: {'; '.join([m for m in mensajes if m][:3])}", "danger")

    db.session.commit()
    return redirect(url_for("sri.retenciones"))


# =====================================================================
# ATS (Anexo Transaccional Simplificado)
# =====================================================================

def _datos_ats(anio, mes):
    inicio = datetime(anio, mes, 1)
    fin = datetime(anio + 1, 1, 1) if mes == 12 else datetime(anio, mes + 1, 1)
    ventas = (Sale.query.filter(Sale.liquidada == True,  # noqa: E712
                                Sale.sale_date >= inicio, Sale.sale_date < fin).all())
    compras = (PurchaseInvoice.query.filter(PurchaseInvoice.invoice_date >= inicio.date(),
                                            PurchaseInvoice.invoice_date < fin.date()).all())
    ret_emit = (Retencion.query.filter(Retencion.tipo == "emitida",
                                       Retencion.fecha >= inicio.date(), Retencion.fecha < fin.date()).all())
    ret_rec = (Retencion.query.filter(Retencion.tipo == "recibida",
                                      Retencion.fecha >= inicio.date(), Retencion.fecha < fin.date()).all())
    return ventas, compras, ret_emit, ret_rec


@sri_bp.route("/ats")
@login_required
@role_required("administrador")
def ats():
    try:
        anio = int(request.args.get("anio", date.today().year))
        mes = int(request.args.get("mes", date.today().month))
    except (TypeError, ValueError):
        anio, mes = date.today().year, date.today().month
    mes = max(1, min(12, mes))
    ventas, compras, ret_emit, ret_rec = _datos_ats(anio, mes)
    return render_template("sri_ats.html", anio=anio, mes=mes,
                           num_ventas=len(ventas), total_ventas=sum(float(v.total_amount or 0) for v in ventas),
                           num_compras=len(compras), total_compras=sum(float(p.total_amount or 0) for p in compras),
                           num_ret_emit=len(ret_emit), num_ret_rec=len(ret_rec),
                           cfg=SriConfig.actual())


@sri_bp.route("/ats/xml")
@login_required
@role_required("administrador")
def ats_xml():
    try:
        anio = int(request.args.get("anio", date.today().year))
        mes = int(request.args.get("mes", date.today().month))
    except (TypeError, ValueError):
        anio, mes = date.today().year, date.today().month
    mes = max(1, min(12, mes))
    cfg = SriConfig.actual()
    if not cfg or not cfg.ruc or not cfg.razon_social:
        flash("Configura primero los datos del SRI.", "danger")
        return redirect(url_for("sri.sri_config"))
    ventas, compras, ret_emit, ret_rec = _datos_ats(anio, mes)
    xml = generar_xml_ats(anio, mes, cfg, ventas, compras, ret_emit, ret_rec)
    return Response(xml, mimetype="application/xml",
                    headers={"Content-Disposition": f"attachment; filename=ATS_{anio}_{str(mes).zfill(2)}.xml"})


# =====================================================================
# VENCIMIENTOS DE IMPUESTOS (recordatorios)
# =====================================================================

@sri_bp.route("/vencimientos")
@login_required
@role_required("administrador")
def vencimientos():
    try:
        anio = int(request.args.get("anio", date.today().year))
    except (TypeError, ValueError):
        anio = date.today().year

    cfg = SriConfig.actual()
    ruc = cfg.ruc if cfg else ""
    dia = dia_vencimiento(ruc)
    iva_pct = 15
    factor = 1 + iva_pct / 100.0
    hoy = date.today()

    filas = []
    for m in range(1, 13):
        inicio = datetime(anio, m, 1)
        fin = datetime(anio + 1, 1, 1) if m == 12 else datetime(anio, m + 1, 1)

        ventas = Sale.query.filter(Sale.liquidada == True,  # noqa: E712
                                   Sale.sale_date >= inicio, Sale.sale_date < fin).all()
        total_ventas = sum(float(s.total_amount or 0) for s in ventas)
        iva_ventas = round(total_ventas - total_ventas / factor, 2)

        compras = PurchaseInvoice.query.filter(PurchaseInvoice.invoice_date >= inicio.date(),
                                               PurchaseInvoice.invoice_date < fin.date()).all()
        iva_compras = round(sum(float(p.total_amount or 0) for p in compras) * (1 - 1 / factor), 2)

        ret_rec = Retencion.query.filter(Retencion.tipo == "recibida",
                                         Retencion.fecha >= inicio.date(), Retencion.fecha < fin.date()).all()
        ret_iva_rec = round(sum(float(r.valor_iva_retenido or 0) for r in ret_rec), 2)

        iva_pagar = round(iva_ventas - iva_compras - ret_iva_rec, 2)

        vy, vm = (anio + 1, 1) if m == 12 else (anio, m + 1)
        venc = date(vy, vm, dia)
        dias = (venc - hoy).days
        if venc < hoy:
            estado = "vencido"
        elif dias <= 7:
            estado = "proximo"
        else:
            estado = "pendiente"

        filas.append({
            "mes": m,
            "nombre": ["", "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio",
                       "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"][m],
            "vence": venc,
            "iva_pagar": iva_pagar,
            "estado": estado,
            "dias": dias,
            "vencido": venc < hoy,
        })

    return render_template("sri_vencimientos.html", filas=filas, anio=anio, dia=dia,
                           ruc=ruc, hoy=hoy, cfg=cfg,
                           generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"))


# =====================================================================
# NOTAS DE CREDITO / DEVOLUCIONES (codDoc 04)
# =====================================================================

@sri_bp.route("/notas-credito")
@login_required
@role_required("administrador")
def notas_credito_list():
    ncs = NotaCredito.query.order_by(NotaCredito.fecha.desc(), NotaCredito.nc_id.desc()).limit(300).all()
    total = sum(float(n.total or 0) for n in ncs)
    return render_template("notas_credito_list.html", notas=ncs, total=total)


def _contexto_nota_credito(sale, form_data=None):
    usuarios = User.query.filter_by(active=True).order_by(User.full_name).all()
    sellers = Seller.query.filter_by(active=True).order_by(Seller.name).all()
    pre_caja = ""
    pre_seller = ""
    if form_data is not None:
        pre_caja = form_data.get("caja_user_id", "")
        pre_seller = form_data.get("seller_id", "")
    else:
        pre_caja = sale.user_id or current_user.user_id
        pre_seller = sale.vendedor_id or ""
        if not pre_seller:
            objetivo = "Administrador" if current_user.is_admin() else (current_user.full_name or "")
            for v in sellers:
                if (v.name or "").strip().lower() == objetivo.strip().lower():
                    pre_seller = v.seller_id
                    break
    return {
        "sale": sale, "cfg": _config_para_venta(sale),
        "usuarios": usuarios, "sellers": sellers,
        "pre_caja": pre_caja, "pre_seller": pre_seller,
        "form_data": form_data,
    }


@sri_bp.route("/notas-credito/nueva/<int:sale_id>", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def nota_credito_nueva(sale_id):
    sale = Sale.query.get_or_404(sale_id)
    cfg = _config_para_venta(sale)

    if request.method == "POST":
        try:
            fecha = datetime.strptime(request.form.get("fecha", ""), "%Y-%m-%d").date()
        except (ValueError, TypeError):
            fecha = date.today()
        motivo = request.form.get("motivo", "devolucion")
        if motivo not in ("devolucion", "cambio", "descuento", "error", "otro"):
            motivo = "devolucion"

        lineas = []
        for d in sale.details:
            try:
                q = int(request.form.get(f"qty_{d.detail_id}") or 0)
            except (TypeError, ValueError):
                q = 0
            if q > 0:
                lineas.append((d, min(q, d.quantity)))

        if not lineas:
            flash("Selecciona al menos una cantidad a devolver.", "danger")
            return render_template("nota_credito_form.html",
                                   **_contexto_nota_credito(sale, request.form))

        total = round(sum(float(d.unit_price) * q for d, q in lineas), 2)

        # Reembolso / salida de efectivo: solo registra la salida de caja, no es venta ni ingreso.
        reembolso = 0.0
        reembolso_txt = (request.form.get("reembolso_efectivo") or "").strip()
        if reembolso_txt:
            monto_reemb = parsear_monto(reembolso_txt)
            reembolso = como_float(redondear(monto_reemb or 0))
        if reembolso < 0:
            flash("El reembolso en efectivo no puede ser negativo.", "danger")
            return render_template("nota_credito_form.html",
                                   **_contexto_nota_credito(sale, request.form))
        if reembolso > total + 0.009:
            flash(f"El reembolso en efectivo (${reembolso:.2f}) no puede superar el total de la nota de crédito (${total:.2f}).", "danger")
            return render_template("nota_credito_form.html",
                                   **_contexto_nota_credito(sale, request.form))

        caja_user_id = None
        raw_caja = (request.form.get("caja_user_id") or "").strip()
        if raw_caja.isdigit():
            u = db.session.get(User, int(raw_caja))
            if u and u.active:
                caja_user_id = u.user_id
        if reembolso > 0 and not caja_user_id:
            flash("Selecciona la caja de donde sale el efectivo a devolver.", "danger")
            return render_template("nota_credito_form.html",
                                   **_contexto_nota_credito(sale, request.form))

        seller_id = None
        raw_seller = (request.form.get("seller_id") or "").strip()
        if raw_seller.isdigit():
            v = db.session.get(Seller, int(raw_seller))
            if v:
                seller_id = v.seller_id
        if not seller_id:
            seller_id = sale.vendedor_id
        if not seller_id and Seller.query.filter_by(active=True).first():
            flash("Selecciona el vendedor responsable de la devolución / salida.", "danger")
            return render_template("nota_credito_form.html",
                                   **_contexto_nota_credito(sale, request.form))

        bodega = sale.bodega or "local"
        nc = NotaCredito(
            numero=f"{fecha.strftime('%Y%m%d')}-NC",
            fecha=fecha, sale_id=sale.sale_id, customer_id=sale.customer_id,
            motivo=motivo, bodega=bodega,
            reembolso_efectivo=reembolso,
            caja_user_id=caja_user_id,
            seller_id=seller_id,
            sri_emisor_id=sale.sri_emisor_id or (cfg.id if cfg else None),
            observaciones=request.form.get("observaciones", "").strip() or None,
            created_by=current_user.user_id,
        )
        db.session.add(nc)
        db.session.flush()

        for d, q in lineas:
            db.session.add(NotaCreditoDetail(
                nc_id=nc.nc_id, product_id=d.product_id, quantity=q,
                unit_price=d.unit_price, unit_cost=d.unit_cost,
            ))
            if d.product:
                _sumar_stock_bodega(d.product, bodega, q)
            db.session.add(InventoryMovement(
                product_id=d.product_id, movement_type="entrada", quantity=q,
                reference_type="nota_credito", reference_id=nc.nc_id,
                user_id=current_user.user_id,
                notes=f"Nota de crédito #{nc.nc_id} (venta #{sale.sale_id}) — {bodega}",
            ))

        iva = 15
        nc.total = total
        nc.subtotal = round(total / (1 + iva / 100.0), 2)
        nc.valor_iva = round(nc.total - nc.subtotal, 2)
        db.session.commit()
        msg = f"Nota de crédito #{nc.nc_id} emitida por ${nc.total:.2f}. Stock devuelto."
        if reembolso > 0:
            msg += f" Salida de efectivo registrada: ${reembolso:.2f}."
        flash(msg, "success")
        registrar("nota_credito_creada",
                  detalle=f"Nota de crédito #{nc.nc_id} por ${nc.total:.2f} (venta #{sale.sale_id}, {motivo}, reembolso ${reembolso:.2f})",
                  entidad="nota_credito", entidad_id=nc.nc_id)
        return redirect(url_for("sri.nota_credito_ride", nc_id=nc.nc_id))

    return render_template("nota_credito_form.html", **_contexto_nota_credito(sale))


@sri_bp.route("/notas-credito/<int:nc_id>")
@login_required
@role_required("administrador")
def nota_credito_ride(nc_id):
    nc = NotaCredito.query.get_or_404(nc_id)
    cfg = _config_para_venta(nc.sale)
    sec_doc = secuencial_doc_sustento(nc.sale)
    num_doc_mod = _numero_comprobante(cfg, sec_doc) if sec_doc else None
    num_nc = _numero_comprobante(cfg, nc.sri_secuencial) if nc.sri_secuencial else None
    return render_template("nota_credito_ride.html", nc=nc, cfg=cfg,
                           num_doc_mod=num_doc_mod, num_nc=num_nc)


@sri_bp.route("/notas-credito/<int:nc_id>/xml")
@login_required
@role_required("administrador")
def nota_credito_xml(nc_id):
    nc = NotaCredito.query.get_or_404(nc_id)
    cfg = _config_para_venta(nc.sale)
    if not cfg or not cfg.ruc or not cfg.razon_social:
        flash("Configura primero los datos del SRI.", "danger")
        return redirect(url_for("sri.sri_config"))
    _clave, xml, error = _nota_credito_xml_guardado(nc, cfg)
    if error or not xml:
        flash(error or "No se pudo generar el XML de la nota de crédito.", "danger")
        return redirect(url_for("sri.notas_credito_list"))
    if "<ds:Signature" not in xml:
        flash("El XML se generó SIN firmar (falta el certificado .p12 o las librerías de firma).", "info")
    return Response(xml, mimetype="application/xml",
                    headers={"Content-Disposition": f"attachment; filename=nota_credito_{nc.nc_id}.xml"})


@sri_bp.route("/notas-credito/<int:nc_id>/enviar", methods=["POST"])
@login_required
@role_required("administrador")
def nota_credito_enviar(nc_id):
    """Firma y envía la nota de crédito al SRI con el emisor de la factura original."""
    nc = NotaCredito.query.get_or_404(nc_id)
    sale = nc.sale
    if not sale or sale.document_type != "factura":
        flash("Solo se envían al SRI notas de crédito de facturas electrónicas.", "danger")
        return redirect(url_for("sri.notas_credito_list"))
    if sale.sri_status != "autorizada":
        flash("La factura original debe estar AUTORIZADA por el SRI antes de enviar la nota de crédito.", "warning")
        return redirect(url_for("sri.notas_credito_list"))
    if nc.sri_status == "autorizada":
        flash(f"La nota de crédito #{nc.nc_id} ya está AUTORIZADA por el SRI; no se reenvía.", "info")
        return redirect(url_for("sri.notas_credito_list"))
    if nc.sri_status == "pendiente" and nc.sri_enviado_at:
        flash("Esta nota de crédito ya fue enviada al SRI. Usa 'Consultar SRI' para revisar su autorización.", "info")
        return redirect(url_for("sri.notas_credito_list"))
    cfg = _config_para_venta(sale)
    if not cfg or not cfg.ruc or not cfg.razon_social:
        flash("Configura primero los datos del emisor en SRI → Configuración.", "danger")
        return redirect(url_for("sri.sri_config"))
    if not cfg.cert_path:
        flash("Para ENVIAR necesitas el certificado digital (.p12) del emisor de la factura.", "warning")
        return redirect(url_for("sri.sri_config"))

    regenerar = nc.sri_status == "rechazada" or not nc.sri_xml
    clave, firmado, error = _nota_credito_xml_guardado(nc, cfg, regenerar=regenerar)
    if error or not firmado or "<ds:Signature" not in firmado:
        flash(error or "No se pudo firmar el XML de la nota de crédito.", "danger")
        return redirect(url_for("sri.notas_credito_list"))

    estado, mensajes = enviar_al_sri(firmado, cfg)
    if estado == "RECIBIDA":
        nc.sri_enviado_at = datetime.now()
        estado_a, numero, fecha_a, mensajes_a = consultar_autorizacion(clave, cfg)
        if estado_a == "AUTORIZADO":
            nc.sri_status = "autorizada"
            nc.sri_autorizado_at = datetime.now()
            flash(f"Nota de crédito #{nc.nc_id} AUTORIZADA por el SRI. N° {numero or ''}", "success")
        else:
            nc.sri_status = "pendiente"
            detalle = "; ".join([m for m in mensajes_a if m][:3])
            flash(f"Recibida por el SRI pero aún no autorizada. {detalle}", "warning")
    else:
        nc.sri_status = "rechazada"
        nc.sri_enviado_at = None
        nc.sri_xml = None
        nc.sri_clave_acceso = None
        detalle = "; ".join([m for m in mensajes if m][:3])
        flash(f"El SRI DEVOLVIÓ la nota de crédito: {detalle}", "danger")
    db.session.commit()
    registrar("nota_credito_sri_enviada",
              detalle=f"Nota de crédito #{nc.nc_id} enviada al SRI (estado {nc.sri_status})",
              entidad="nota_credito", entidad_id=nc.nc_id)
    return redirect(url_for("sri.notas_credito_list"))


@sri_bp.route("/notas-credito/<int:nc_id>/consultar", methods=["POST"])
@login_required
@role_required("administrador")
def nota_credito_consultar(nc_id):
    """Consulta en el SRI la autorización de una nota de crédito ya enviada."""
    nc = NotaCredito.query.get_or_404(nc_id)
    if nc.sri_status == "autorizada":
        flash(f"La nota de crédito #{nc.nc_id} ya está AUTORIZADA por el SRI.", "info")
        return redirect(url_for("sri.notas_credito_list"))
    if not nc.sri_clave_acceso:
        flash("Esta nota de crédito aún no tiene clave de acceso; primero debes enviarla al SRI.", "warning")
        return redirect(url_for("sri.notas_credito_list"))
    cfg = _config_para_venta(nc.sale)
    estado_a, numero, fecha_a, mensajes_a = consultar_autorizacion(nc.sri_clave_acceso, cfg)
    if estado_a == "AUTORIZADO":
        nc.sri_status = "autorizada"
        nc.sri_autorizado_at = datetime.now()
        db.session.commit()
        flash(f"Nota de crédito #{nc.nc_id} AUTORIZADA por el SRI. N° {numero or ''}", "success")
    else:
        detalle = "; ".join([m for m in mensajes_a if m][:3])
        if estado_a == "NO AUTORIZADO":
            flash(f"El SRI informa que la nota de crédito #{nc.nc_id} NO está autorizada. {detalle}", "warning")
        else:
            flash(f"La nota de crédito #{nc.nc_id} sigue pendiente en el SRI ({estado_a or 'sin respuesta'}). {detalle}", "warning")
    return redirect(url_for("sri.notas_credito_list"))


@sri_bp.route("/notas-credito/<int:nc_id>/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def nota_credito_eliminar(nc_id):
    nc = NotaCredito.query.get_or_404(nc_id)
    if nc.sri_status == "autorizada" or (nc.sri_status == "pendiente" and nc.sri_enviado_at):
        flash("No se puede eliminar una nota de crédito autorizada o enviada al SRI.", "danger")
        return redirect(url_for("sri.notas_credito_list"))
    bodega = nc.bodega or "local"
    for d in nc.details:
        if d.product:
            _restar_stock_bodega(d.product, bodega, d.quantity)
    for m in InventoryMovement.query.filter_by(reference_type="nota_credito", reference_id=nc.nc_id).all():
        db.session.delete(m)
    db.session.delete(nc)
    db.session.commit()
    flash("Nota de crédito eliminada. Stock revertido.", "info")
    registrar("nota_credito_eliminada", detalle=f"Nota de crédito #{nc_id} eliminada", entidad="nota_credito", entidad_id=nc_id)
    return redirect(url_for("sri.notas_credito_list"))

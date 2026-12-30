#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Importador SISCOM -> NovaSysT (historial de compras por año).

Carga las compras historicas de SISCOM en tablas separadas
(hist_compras, hist_compra_detalles, hist_compra_pagos) para no tocar las
compras/inventario operativos de NovaSysT.

Por defecto corre en MODO SIMULACION. Para aplicar:
  python herramientas/importar_siscom_compras_historial.py --anio 2026
  python herramientas/importar_siscom_compras_historial.py --anio 2026 --aplicar --database-url sqlite:///C:/ruta/local.db
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
import unicodedata
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

ORIGEN_POR_DEFECTO = r"D:\MIGRACION_NOVASYST_20261222\03_datos\datos_extraidos.sqlite"

MAPEO_FORMA_PAGO = {
    28: ("cheque", "Cheque al día"),
    29: ("efectivo", "Efectivo"),
    39: ("credito", "Crédito"),
}


def log(msg=""):
    print(msg, flush=True)


def norm(texto):
    s = unicodedata.normalize("NFKD", str(texto or "").strip().lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s).strip()


def limpiar(texto, maxlen=None):
    s = re.sub(r"\s+", " ", str(texto or "")).strip()
    if maxlen and len(s) > maxlen:
        s = s[:maxlen].rstrip()
    return s


def dec2(valor):
    try:
        return float(Decimal(str(valor if valor not in (None, "") else 0)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError, TypeError):
        return 0.0


def entero(valor):
    try:
        if valor in (None, ""):
            return None
        return int(float(valor))
    except (ValueError, TypeError):
        return None


def parse_fecha(valor):
    if not valor:
        return None
    s = str(valor).strip().replace("T", " ")
    if not s:
        return None
    if "." in s:
        s = s.split(".", 1)[0]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(s[:19], fmt)
            if dt.year <= 1900:
                return None
            return dt
        except ValueError:
            continue
    return None


def nombre_persona(p):
    if not p:
        return ""
    return limpiar(" ".join(x for x in [p.get("Nombres"), p.get("Apellidos")] if x), 200)


def parsear_args():
    ap = argparse.ArgumentParser(description="Importador SISCOM -> NovaSysT (historial de compras por año)")
    ap.add_argument("--origen", default=ORIGEN_POR_DEFECTO, help="SQLite exportado de SISCOM")
    ap.add_argument("--anio", type=int, default=2026, help="Año a importar (por fecha de la compra)")
    ap.add_argument("--desde", default="",
                    help="Modo delta: importa/actualiza solo compras con fecha >= esta fecha-hora (ej. '2026-12-22 00:00:00'), conservando el resto del año ya importado.")
    ap.add_argument("--aplicar", action="store_true", help="Escribe en la base destino (sin esto solo simula)")
    ap.add_argument("--database-url", default="", help="Destino SQLAlchemy. Ej: sqlite:///C:/temp/novasyst.db")
    ap.add_argument("--permitir-produccion", action="store_true",
                    help="Permite escribir en una base que no sea SQLite local")
    ap.add_argument("--reporte", default="", help="Ruta del reporte JSON (opcional)")
    return ap.parse_args()


def _abrir_origen(origen):
    if not os.path.isfile(origen):
        raise SystemExit(f"No existe el archivo origen: {origen}")
    con = sqlite3.connect(f"file:{origen.replace(os.sep, '/')}?mode=ro", uri=True)
    con.row_factory = lambda cursor, fila: {
        col[0]: fila[idx] for idx, col in enumerate(cursor.description)
    }
    return con


def cargar_plan(origen, anio, desde=None):
    con = _abrir_origen(origen)
    cur = con.cursor()
    desde_txt = f"{anio:04d}-01-01"
    hasta_txt = f"{anio + 1:04d}-01-01"
    if desde:
        dt_desde = parse_fecha(desde)
        if not dt_desde:
            raise SystemExit(f"Fecha --desde inválida: {desde}")
        desde_txt = dt_desde.strftime("%Y-%m-%d %H:%M:%S")

    personas = {}
    for r in cur.execute("SELECT IdPersona, NumeroIdentificacion, Nombres, Apellidos FROM Persona"):
        personas[entero(r["IdPersona"])] = r
    proveedor_persona = {}
    for r in cur.execute("SELECT IDProveedor, IDPersona FROM Proveedor"):
        proveedor_persona[entero(r["IDProveedor"])] = entero(r["IDPersona"])

    articulo_codigo = {}
    articulo_nombre = {}
    for r in cur.execute("SELECT IDArticulo, Codigo, Nombre FROM Articulo"):
        aid = entero(r["IDArticulo"])
        articulo_codigo[aid] = limpiar(r.get("Codigo"), 60)
        articulo_nombre[aid] = limpiar(r.get("Nombre"), 250)

    tipos_cancelacion = {}
    for r in cur.execute("SELECT IDTipoCancelacion, Codigo, Descripcion FROM TipoCancelacion"):
        tipos_cancelacion[entero(r["IDTipoCancelacion"])] = {
            "codigo": limpiar(r.get("Codigo"), 20),
            "descripcion": limpiar(r.get("Descripcion"), 100),
        }

    compras = []
    for r in cur.execute("""
        SELECT c.IDCompra, c.Numero, c.Fecha, c.IDProveedor, c.NumeroFacturaProveedor,
               c.SerieSecuencia, c.Autorizacion, c.FechaFacturaProveedor, c.Base, c.SubTotal0,
               c.ValorIVA, c.PorcentajeIVA, c.ValorRetencionFuente, c.ValorRetencionIVA,
               c.Total, c.Saldo, c.IDTipoFormaPago, c.IndicadorCancelacion, c.FechaVencimientoCredito,
               c.Observacion, c.EstadoRegistro, c.NumeroIdentificacion
        FROM Compra c
        WHERE c.Fecha >= ? AND c.Fecha < ?
        ORDER BY c.IDCompra
    """, (desde_txt, hasta_txt)):
        cid = entero(r["IDCompra"])
        fecha = parse_fecha(r["Fecha"])
        if cid is None or fecha is None:
            continue
        prov_id = entero(r.get("IDProveedor"))
        persona = personas.get(proveedor_persona.get(prov_id)) if prov_id else None
        prov_nombre = nombre_persona(persona) or f"Proveedor {prov_id or '—'}"
        prov_ident = limpiar(r.get("NumeroIdentificacion"), 30) or (
            limpiar(persona.get("NumeroIdentificacion"), 30) if persona else None)
        saldo = dec2(r.get("Saldo"))
        credito = entero(r.get("IDTipoFormaPago")) == 2 or saldo > 0.01
        compras.append({
            "id": cid,
            "anio": fecha.year,
            "fecha": fecha,
            "numero": entero(r.get("Numero")),
            "numero_factura": limpiar(r.get("NumeroFacturaProveedor"), 80) or None,
            "serie_secuencia": limpiar(r.get("SerieSecuencia"), 40) or None,
            "autorizacion": limpiar(r.get("Autorizacion"), 80) or None,
            "fecha_factura": parse_fecha(r.get("FechaFacturaProveedor")),
            "estado": "activa" if (r.get("EstadoRegistro") or "A") == "A" else "inactiva",
            "pagada": entero(r.get("IndicadorCancelacion")) == 1,
            "proveedor_legacy_id": prov_id,
            "proveedor_nombre": prov_nombre[:200],
            "proveedor_identificacion": prov_ident or None,
            "supplier_id": None,
            "payment_type": "credito" if credito else "contado",
            "forma_pago": None,
            "forma_pago_label": None,
            "base": dec2(r.get("Base")),
            "subtotal_0": dec2(r.get("SubTotal0")),
            "iva": dec2(r.get("ValorIVA")),
            "iva_pct": dec2(r.get("PorcentajeIVA")),
            "retencion_fuente": dec2(r.get("ValorRetencionFuente")),
            "retencion_iva": dec2(r.get("ValorRetencionIVA")),
            "total": dec2(r.get("Total")),
            "saldo": saldo,
            "fecha_vencimiento": parse_fecha(r.get("FechaVencimientoCredito")),
            "observacion": limpiar(r.get("Observacion"), 500) or None,
        })

    ids_compras = {c["id"] for c in compras}

    detalles = []
    for r in cur.execute("""
        SELECT d.IDDetalleCompra, d.IDCompra, d.Linea, d.IDArticulo, d.Cantidad,
               d.PrecioCompra, d.CostoUnitario, d.PorcentajeDescuento, d.EstadoRegistro
        FROM DetalleCompra d
        JOIN Compra c ON c.IDCompra = d.IDCompra
        WHERE c.Fecha >= ? AND c.Fecha < ?
        ORDER BY d.IDCompra, d.Linea, d.IDDetalleCompra
    """, (desde_txt, hasta_txt)):
        cid = entero(r["IDCompra"])
        if cid not in ids_compras:
            continue
        aid = entero(r.get("IDArticulo"))
        cantidad = float(r.get("Cantidad") or 0)
        precio = r.get("CostoUnitario")
        if not precio or float(precio) <= 0:
            precio = r.get("PrecioCompra") or 0
        precio = float(precio or 0)
        desc = float(r.get("PorcentajeDescuento") or 0)
        detalles.append({
            "compra_id": cid,
            "legacy_detalle_id": entero(r.get("IDDetalleCompra")),
            "linea": entero(r.get("Linea")),
            "legacy_articulo_id": aid,
            "product_id": None,
            "codigo": articulo_codigo.get(aid) or None,
            "nombre": articulo_nombre.get(aid) or "Producto",
            "cantidad": round(cantidad, 2),
            "precio_unitario": round(precio, 4),
            "descuento_pct": round(desc, 2),
            "total_linea": dec2(cantidad * precio * (1 - desc / 100.0)),
            "estado_registro": limpiar(r.get("EstadoRegistro"), 2) or "A",
        })

    pagos = []
    pagos_por_compra = defaultdict(list)
    for r in cur.execute("""
        SELECT f.IDDetalleFormaPagoCompra, f.IDDocumentoReferencial, f.Linea, f.IDTipoCancelacion,
               f.Valor, f.Saldo, f.NumeroDocumentoPago, f.NumeroCuentaBancaria, f.FechaPagoDocumento,
               f.EstadoRegistro, tc.Descripcion AS tc_desc
        FROM DetalleFormaPagoCompra f
        JOIN Compra c ON c.IDCompra = f.IDDocumentoReferencial
        LEFT JOIN TipoCancelacion tc ON tc.IDTipoCancelacion = f.IDTipoCancelacion
        WHERE c.Fecha >= ? AND c.Fecha < ?
        ORDER BY f.IDDocumentoReferencial, f.Linea, f.IDDetalleFormaPagoCompra
    """, (desde_txt, hasta_txt)):
        cid = entero(r["IDDocumentoReferencial"])
        if cid not in ids_compras:
            continue
        tc_id = entero(r.get("IDTipoCancelacion"))
        if tc_id in MAPEO_FORMA_PAGO:
            forma, label = MAPEO_FORMA_PAGO[tc_id]
        else:
            info = tipos_cancelacion.get(tc_id) or {}
            label = info.get("descripcion") or (r.get("tc_desc") or "Otro")
            forma = "otro"
        ref = limpiar(r.get("NumeroDocumentoPago"), 100) or limpiar(r.get("NumeroCuentaBancaria"), 100) or None
        pago = {
            "compra_id": cid,
            "legacy_pago_id": entero(r.get("IDDetalleFormaPagoCompra")),
            "linea": entero(r.get("Linea")),
            "forma_pago": forma,
            "forma_pago_label": label[:100],
            "tipo_cancelacion_id": tc_id,
            "monto": dec2(r.get("Valor")),
            "saldo": dec2(r.get("Saldo")),
            "referencia": ref,
            "fecha_pago": parse_fecha(r.get("FechaPagoDocumento")),
            "estado_registro": limpiar(r.get("EstadoRegistro"), 2) or "A",
        }
        pagos.append(pago)
        pagos_por_compra[cid].append(pago)

    for c in compras:
        lista = pagos_por_compra.get(c["id"], [])
        if not lista:
            c["forma_pago"] = ""
            c["forma_pago_label"] = "—"
            continue
        formas, labels = [], []
        for p in lista:
            if p["forma_pago"] not in formas:
                formas.append(p["forma_pago"])
            if p["forma_pago_label"] not in labels:
                labels.append(p["forma_pago_label"])
        if len(formas) == 1:
            c["forma_pago"] = formas[0]
            c["forma_pago_label"] = labels[0][:60]
        else:
            c["forma_pago"] = "mixto"
            c["forma_pago_label"] = "Mixto"

    activas_ids = {c["id"] for c in compras if c["estado"] == "activa"}
    resumen = {
        "anio": anio,
        "compras_total": len(compras),
        "compras_total_monto": round(sum(c["total"] for c in compras), 2),
        "saldo_total": round(sum(c["saldo"] for c in compras), 2),
        "detalles_total": len(detalles),
        "detalles_activas": sum(1 for d in detalles if d["compra_id"] in activas_ids),
        "pagos_total": len(pagos),
        "pagos_total_monto": round(sum(p["monto"] for p in pagos), 2),
    }
    for estado in ("activa", "inactiva"):
        lista = [c for c in compras if c["estado"] == estado]
        resumen[f"compras_{estado}"] = len(lista)
        resumen[f"compras_{estado}_monto"] = round(sum(c["total"] for c in lista), 2)
    resumen["saldo_activas"] = round(sum(c["saldo"] for c in compras if c["estado"] == "activa"), 2)
    resumen["saldo_inactivas"] = round(sum(c["saldo"] for c in compras if c["estado"] == "inactiva"), 2)

    con.close()
    return {"compras": compras, "detalles": detalles, "pagos": pagos, "resumen": resumen}


def _url_segura(url):
    if not url:
        return "(ninguno: simulacion)"
    try:
        from urllib.parse import urlparse
        u = urlparse(url.replace("mysql+pymysql://", "mysql://"))
        if u.scheme and u.hostname:
            puerto = f":{u.port}" if u.port else ""
            return f"{u.scheme}://{u.hostname}{puerto}/{u.path.lstrip('/')}"
    except Exception:
        pass
    return "(destino configurado)"


def aplicar_plan(plan, args):
    raiz = str(Path(__file__).resolve().parent.parent)
    if raiz not in sys.path:
        sys.path.insert(0, raiz)
    from app import create_app
    from app.extensions import db
    from app import models

    anio = args.anio
    app = create_app()
    with app.app_context():
        db.create_all()

        prod_map = {}
        for pid, sku in db.session.query(models.Product.product_id, models.Product.sku).all():
            if sku:
                prod_map[norm(sku)] = pid
        prov_ruc, prov_nombre = {}, {}
        for sid, ruc, nombre in db.session.query(
                models.Supplier.supplier_id, models.Supplier.ruc, models.Supplier.name).all():
            if ruc:
                prov_ruc[norm(ruc)] = sid
            if nombre:
                prov_nombre.setdefault(norm(nombre), sid)

        compras = plan["compras"]
        detalles = plan["detalles"]
        pagos = plan["pagos"]

        prov_match = 0
        for c in compras:
            sid = None
            if c.get("proveedor_identificacion"):
                sid = prov_ruc.get(norm(c["proveedor_identificacion"]))
            if not sid and c.get("proveedor_nombre"):
                sid = prov_nombre.get(norm(c["proveedor_nombre"]))
            c["supplier_id"] = sid
            if sid:
                prov_match += 1
        prod_match = 0
        for d in detalles:
            pid = prod_map.get(norm(d["codigo"])) if d.get("codigo") else None
            d["product_id"] = pid
            if pid:
                prod_match += 1

        cambios = {
            "compras_insertadas": 0, "detalles_insertados": 0, "pagos_insertados": 0,
            "compras_eliminadas_previamente": 0,
            "proveedores_vinculados": prov_match, "lineas_vinculadas_producto": prod_match,
        }

        es_delta = bool(getattr(args, "desde", ""))
        if es_delta:
            ids_plan = [c["id"] for c in compras]
            ids_previos = []
            for i in range(0, len(ids_plan), 5000):
                chunk = ids_plan[i:i + 5000]
                ids_previos.extend(r[0] for r in db.session.query(models.HistorialCompra.id).filter(
                    models.HistorialCompra.id.in_(chunk)).all())
        else:
            ids_previos = [r[0] for r in db.session.query(models.HistorialCompra.id).filter_by(anio=anio).all()]
        cambios["compras_eliminadas_previamente"] = len(ids_previos)
        for i in range(0, len(ids_previos), 5000):
            chunk = ids_previos[i:i + 5000]
            db.session.execute(models.HistorialCompraPago.__table__.delete().where(
                models.HistorialCompraPago.compra_id.in_(chunk)))
            db.session.execute(models.HistorialCompraDetalle.__table__.delete().where(
                models.HistorialCompraDetalle.compra_id.in_(chunk)))
        for i in range(0, len(ids_previos), 5000):
            chunk = ids_previos[i:i + 5000]
            db.session.execute(models.HistorialCompra.__table__.delete().where(
                models.HistorialCompra.id.in_(chunk)))
        db.session.commit()
        print(f"  Reemplazo previo ({'delta por ID' if es_delta else 'año completo'}): {len(ids_previos)} compra(s) eliminadas", flush=True)

        for i in range(0, len(compras), 500):
            db.session.execute(models.HistorialCompra.__table__.insert(), compras[i:i + 500])
            db.session.commit()
            cambios["compras_insertadas"] += len(compras[i:i + 500])
            print(f"  Compras insertadas: {cambios['compras_insertadas']}/{len(compras)}", flush=True)
        for i in range(0, len(detalles), 1000):
            db.session.execute(models.HistorialCompraDetalle.__table__.insert(), detalles[i:i + 1000])
            db.session.commit()
            cambios["detalles_insertados"] += len(detalles[i:i + 1000])
            print(f"  Detalles insertados: {cambios['detalles_insertados']}/{len(detalles)}", flush=True)
        for i in range(0, len(pagos), 1000):
            db.session.execute(models.HistorialCompraPago.__table__.insert(), pagos[i:i + 1000])
            db.session.commit()
            cambios["pagos_insertados"] += len(pagos[i:i + 1000])
            print(f"  Pagos insertados: {cambios['pagos_insertados']}/{len(pagos)}", flush=True)

        HC = models.HistorialCompra
        r = plan["resumen"]
        if es_delta:
            ids_val = [c["id"] for c in compras]
            t_compras = t_act = t_det = t_pag = 0
            t_act_monto = t_saldo = t_pag_monto = 0.0
            for i in range(0, len(ids_val), 2000):
                chunk = ids_val[i:i + 2000]
                t_compras += HC.query.filter(HC.id.in_(chunk)).count()
                t_act += HC.query.filter(HC.id.in_(chunk), HC.estado == "activa").count()
                t_act_monto += float(db.session.query(
                    db.func.coalesce(db.func.sum(HC.total), 0)
                ).filter(HC.id.in_(chunk), HC.estado == "activa").scalar() or 0)
                t_saldo += float(db.session.query(
                    db.func.coalesce(db.func.sum(HC.saldo), 0)
                ).filter(HC.id.in_(chunk)).scalar() or 0)
                t_det += db.session.query(db.func.count(models.HistorialCompraDetalle.id)).filter(
                    models.HistorialCompraDetalle.compra_id.in_(chunk)).scalar() or 0
                p_n, p_m = db.session.query(
                    db.func.count(models.HistorialCompraPago.id),
                    db.func.coalesce(db.func.sum(models.HistorialCompraPago.monto), 0)
                ).filter(models.HistorialCompraPago.compra_id.in_(chunk)).one()
                t_pag += int(p_n or 0); t_pag_monto += float(p_m or 0)
            t_act_monto = round(t_act_monto, 2); t_saldo = round(t_saldo, 2)
            t_pag_monto = round(t_pag_monto, 2)
        else:
            t_compras = HC.query.filter_by(anio=anio).count()
            t_act, t_act_monto = db.session.query(
                db.func.count(HC.id), db.func.coalesce(db.func.sum(HC.total), 0)
            ).filter(HC.anio == anio, HC.estado == "activa").one()
            t_saldo = db.session.query(db.func.coalesce(db.func.sum(HC.saldo), 0)).filter(
                HC.anio == anio).scalar()
            t_det = db.session.query(db.func.count(models.HistorialCompraDetalle.id)).join(
                HC, HC.id == models.HistorialCompraDetalle.compra_id).filter(HC.anio == anio).scalar()
            t_pag, t_pag_monto = db.session.query(
                db.func.count(models.HistorialCompraPago.id),
                db.func.coalesce(db.func.sum(models.HistorialCompraPago.monto), 0)
            ).join(HC, HC.id == models.HistorialCompraPago.compra_id).filter(HC.anio == anio).one()

        faltantes = []
        if t_compras != r["compras_total"]:
            faltantes.append(f"compras {t_compras} != {r['compras_total']}")
        if int(t_act or 0) != r["compras_activa"]:
            faltantes.append(f"activas {t_act} != {r['compras_activa']}")
        if abs(float(t_act_monto or 0) - r["compras_activa_monto"]) > 0.02:
            faltantes.append(f"monto activas {float(t_act_monto):.2f} != {r['compras_activa_monto']:.2f}")
        if abs(float(t_saldo or 0) - r["saldo_total"]) > 0.02:
            faltantes.append(f"saldo {float(t_saldo):.2f} != {r['saldo_total']:.2f}")
        if int(t_det or 0) != r["detalles_total"]:
            faltantes.append(f"detalles {t_det} != {r['detalles_total']}")
        if int(t_pag or 0) != r["pagos_total"]:
            faltantes.append(f"pagos {t_pag} != {r['pagos_total']}")
        if abs(float(t_pag_monto or 0) - r["pagos_total_monto"]) > 0.02:
            faltantes.append(f"monto pagos {float(t_pag_monto):.2f} != {r['pagos_total_monto']:.2f}")

        validacion = {
            "ok": not faltantes, "faltantes": faltantes,
            "compras_target": t_compras,
            "activas_target": int(t_act or 0),
            "activas_monto_target": round(float(t_act_monto or 0), 2),
            "saldo_target": round(float(t_saldo or 0), 2),
            "detalles_target": int(t_det or 0),
            "pagos_target": int(t_pag or 0),
            "pagos_monto_target": round(float(t_pag_monto or 0), 2),
        }
        return cambios, validacion


def main():
    args = parsear_args()
    destino_url = args.database_url or os.environ.get("DATABASE_URL", "")
    if args.aplicar:
        if not destino_url:
            raise SystemExit("Para --aplicar indique --database-url o la variable DATABASE_URL.")
        es_sqlite = destino_url.lower().startswith("sqlite")
        if not es_sqlite and not args.permitir_produccion:
            raise SystemExit("Destino no SQLite bloqueado por seguridad. Use una base local o agregue --permitir-produccion.")
        os.environ["DATABASE_URL"] = destino_url
    else:
        destino_url = ""

    log("Leyendo compras de SISCOM (solo lectura)...")
    t0 = datetime.now()
    plan = cargar_plan(args.origen, args.anio, desde=args.desde or None)
    log(f"Origen leido en {(datetime.now() - t0).total_seconds():.1f}s")

    reporte = {
        "generado": datetime.now().isoformat(timespec="seconds"),
        "modo": "aplicado" if args.aplicar else "simulacion",
        "origen": args.origen,
        "destino": _url_segura(destino_url) if destino_url else "(ninguno: simulacion)",
        "opciones": {"anio": args.anio, "desde": args.desde or None},
        "resumen": plan["resumen"],
    }
    if args.aplicar:
        log("Aplicando historial de compras en la base destino...")
        t1 = datetime.now()
        cambios, validacion = aplicar_plan(plan, args)
        log(f"Importacion aplicada en {(datetime.now() - t1).total_seconds():.1f}s")
        reporte["cambios"] = cambios
        reporte["validacion"] = validacion
    else:
        reporte["validacion"] = None

    r = plan["resumen"]
    log("")
    log("=== RESUMEN HISTORIAL DE COMPRAS SISCOM -> NOVASYST ===")
    log(f"Modo: {reporte['modo']} | Año: {r['anio']}")
    log(f"Compras {r['anio']}: {r['compras_total']} por ${r['compras_total_monto']:,.2f} | Saldo: ${r['saldo_total']:,.2f}")
    log(f"  Activas: {r['compras_activa']} por ${r['compras_activa_monto']:,.2f} | Saldo activas: ${r['saldo_activas']:,.2f}")
    log(f"  Inactivas: {r['compras_inactiva']} por ${r['compras_inactiva_monto']:,.2f} | Saldo inactivas: ${r['saldo_inactivas']:,.2f}")
    log(f"Detalles: {r['detalles_total']} (activas: {r['detalles_activas']}) | Pagos: {r['pagos_total']} por ${r['pagos_total_monto']:,.2f}")
    if args.aplicar:
        c = reporte["cambios"]; v = reporte["validacion"]
        log("")
        log("=== CAMBIOS APLICADOS ===")
        log(f"Compras insertadas: {c['compras_insertadas']} | Detalles: {c['detalles_insertados']} | Pagos: {c['pagos_insertados']}")
        log(f"Compras previas reemplazadas: {c['compras_eliminadas_previamente']} | "
            f"Proveedores vinculados: {c['proveedores_vinculados']} | Lineas vinculadas a producto: {c['lineas_vinculadas_producto']}")
        log(f"Validacion: {'OK' if v['ok'] else 'CON DIFERENCIAS'}")
        if not v["ok"]:
            log(f"  Faltantes: {v['faltantes']}")
    else:
        log("")
        log("MODO SIMULACION: no se escribio nada. Agregue --aplicar y --database-url para cargar en una base local.")

    ruta_reporte = args.reporte or os.path.join(
        tempfile.gettempdir(), f"reporte_importacion_siscom_compras_{args.anio}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
    Path(ruta_reporte).parent.mkdir(parents=True, exist_ok=True)
    with open(ruta_reporte, "w", encoding="utf-8") as f:
        json.dump(reporte, f, ensure_ascii=False, indent=2)
    log(f"Reporte guardado en: {ruta_reporte}")
    if args.aplicar and not reporte["validacion"]["ok"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()

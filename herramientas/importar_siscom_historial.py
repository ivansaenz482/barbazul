#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Importador SISCOM -> NovaSysT (Fase 2: historial de ventas por año).

Carga las ventas historicas de SISCOM en tablas separadas
(hist_ventas, hist_venta_detalles, hist_venta_pagos) para no tocar las tablas
operativas (sales, sale_details, payments): no altera stock, caja, secuenciales
SRI ni reportes actuales. Cada factura conserva su RUC/emisor original
(multi-RUC) y las notas de venta quedan como documento sin RUC.

Por defecto corre en MODO SIMULACION: no escribe nada y solo muestra/guarda un
reporte. Para aplicar se debe pasar --aplicar y una base destino SQLite local
(o autorizar explicitamente MySQL con --permitir-produccion).

Uso:
  python herramientas/importar_siscom_historial.py --anio 2026
  python herramientas/importar_siscom_historial.py --anio 2026 --aplicar --database-url sqlite:///C:/ruta/local.db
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

# Forma de pago segun TipoCancelacion de SISCOM
MAPEO_FORMA_PAGO = {
    1: ("efectivo", "Efectivo"),
    2: ("credito", "Crédito"),
    3: ("deposito", "Depósito a cuenta"),
    6: ("otro", "Factura de Proveedor"),
    27: ("transferencia", "Transferencia"),
    48: ("tarjeta_credito", "Tarjeta de Crédito"),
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
    ap = argparse.ArgumentParser(description="Importador SISCOM -> NovaSysT (historial de ventas por año)")
    ap.add_argument("--origen", default=ORIGEN_POR_DEFECTO, help="SQLite exportado de SISCOM")
    ap.add_argument("--anio", type=int, default=2026, help="Año a importar (por fecha de la venta)")
    ap.add_argument("--desde", default="",
                    help="Modo delta: importa/actualiza solo ventas con fecha >= esta fecha-hora (ej. '2026-12-22 00:00:00'), conservando el resto del año ya importado.")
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

    # ---------------- Catalogos auxiliares de origen ----------------
    personas = {}
    for r in cur.execute("SELECT IdPersona, NumeroIdentificacion, Nombres, Apellidos FROM Persona"):
        personas[entero(r["IdPersona"])] = r

    cliente_persona = {}
    for r in cur.execute("SELECT IDCliente, IDPersona FROM Cliente"):
        cliente_persona[entero(r["IDCliente"])] = entero(r["IDPersona"])

    eventual_persona = {}
    for r in cur.execute("SELECT IDClienteEventual, IDPersona FROM ClienteEventual"):
        eventual_persona[entero(r["IDClienteEventual"])] = entero(r["IDPersona"])

    vendedores = {}
    for r in cur.execute("""SELECT v.IDVendedor, p.Nombres, p.Apellidos
                            FROM Vendedor v
                            LEFT JOIN Empleado e ON e.IDEmpleado = v.IDEmpleado
                            LEFT JOIN Persona p ON p.IdPersona = e.IDPersona"""):
        vendedores[entero(r["IDVendedor"])] = nombre_persona(r) or f"Vendedor {r['IDVendedor']}"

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

    # ---------------- Ventas del año ----------------
    ventas = []
    for r in cur.execute("""
        SELECT v.IDVenta, v.Numero, v.IDTipo, v.Fecha, v.Total, v.BaseNo0, v.Base0, v.ValorIVA,
               v.SaldoCredito, v.IndicadorAnulacion, v.EstadoRegistro, v.IDTipoFormaPago,
               v.Observacion, v.IDCliente, v.IDClienteEventual, v.IDVendedor,
               v.ruc_empresa, v.raz_socialempresa, v.num_establecimiento, v.pto_emision,
               v.sec_factura, v.clave_acceso, v.sri_autorizado, v.sri_fecha, v.ambiente,
               v.num_identcliente, v.raz_socialcliente,
               va.FechaAnulacion, va.Observacion AS AnulacionObservacion
        FROM Venta v
        LEFT JOIN VentaAnulada va ON va.IDVentaAnulada = v.IDVenta
        WHERE v.Fecha >= ? AND v.Fecha < ?
        ORDER BY v.IDVenta
    """, (desde_txt, hasta_txt)):
        vid = entero(r["IDVenta"])
        fecha = parse_fecha(r["Fecha"])
        if vid is None or fecha is None:
            continue

        # Cliente
        cli_tipo = "generico"
        cli_legacy = None
        cli_nombre = "Consumidor Final"
        cli_ident = None
        id_cli = entero(r.get("IDCliente"))
        id_eve = entero(r.get("IDClienteEventual"))
        persona = None
        if id_cli:
            cli_tipo = "formal"
            cli_legacy = id_cli
            persona = personas.get(cliente_persona.get(id_cli))
        elif id_eve:
            cli_tipo = "eventual"
            cli_legacy = id_eve
            persona = personas.get(eventual_persona.get(id_eve))
        nombre_sri = limpiar(r.get("raz_socialcliente"), 200)
        ident_sri = limpiar(r.get("num_identcliente"), 30)
        if nombre_sri:
            cli_nombre = nombre_sri
        elif persona:
            cli_nombre = nombre_persona(persona) or "Consumidor Final"
        cli_ident = ident_sri or (limpiar(persona.get("NumeroIdentificacion"), 30) if persona else None)

        # Documento / emisor
        ruc = limpiar(r.get("ruc_empresa"), 20) or None
        emisor_nombre = limpiar(r.get("raz_socialempresa"), 150) or None
        id_tipo = entero(r.get("IDTipo"))
        es_factura = bool(ruc) or id_tipo in (3, 16)
        documento = "factura" if es_factura else "nota_venta"
        documento_label = "Factura" if es_factura else "Nota de Venta"
        establecimiento = limpiar(r.get("num_establecimiento"), 10) or None
        punto_emision = limpiar(r.get("pto_emision"), 10) or None
        secuencial = limpiar(r.get("sec_factura"), 20) or None
        numero = entero(r.get("Numero"))
        if es_factura and establecimiento and punto_emision and secuencial:
            numero_documento = f"{establecimiento}-{punto_emision}-{secuencial}"
        elif numero is not None:
            numero_documento = f"{'F' if es_factura else 'NV'}-{numero}"
        else:
            numero_documento = f"#{vid}"

        # Estado
        anulada = entero(r.get("IndicadorAnulacion")) == 1
        if anulada:
            estado = "anulada"
        elif (r.get("EstadoRegistro") or "A") == "A":
            estado = "activa"
        else:
            estado = "inactiva"

        saldo = dec2(r.get("SaldoCredito"))
        credito = (entero(r.get("IDTipoFormaPago")) == 2) or saldo > 0.01
        vendedor_id = entero(r.get("IDVendedor"))

        ventas.append({
            "id": vid,
            "anio": fecha.year,
            "fecha": fecha,
            "numero": numero,
            "numero_documento": numero_documento,
            "documento": documento,
            "documento_label": documento_label,
            "estado": estado,
            "anulada": anulada,
            "anulacion_fecha": parse_fecha(r.get("FechaAnulacion")) if anulada else None,
            "anulacion_motivo": limpiar(r.get("AnulacionObservacion"), 255) or None if anulada else None,
            "ruc_emisor": ruc,
            "emisor_nombre": emisor_nombre,
            "establecimiento": establecimiento,
            "punto_emision": punto_emision,
            "secuencial": secuencial,
            "clave_acceso": limpiar(r.get("clave_acceso"), 80) or None,
            "sri_autorizado": entero(r.get("sri_autorizado")) == 1,
            "sri_fecha": parse_fecha(r.get("sri_fecha")),
            "ambiente": limpiar(r.get("ambiente"), 20) or None,
            "cliente_tipo": cli_tipo,
            "cliente_legacy_id": cli_legacy,
            "cliente_nombre": cli_nombre,
            "cliente_identificacion": cli_ident or None,
            "customer_id": None,
            "vendedor_legacy_id": vendedor_id,
            "vendedor_nombre": vendedores.get(vendedor_id) if vendedor_id else None,
            "payment_type": "credito" if credito else "contado",
            "forma_pago": None,
            "forma_pago_label": None,
            "base_imponible": dec2(r.get("BaseNo0")),
            "base_0": dec2(r.get("Base0")),
            "iva": dec2(r.get("ValorIVA")),
            "total": dec2(r.get("Total")),
            "saldo": saldo,
            "observacion": limpiar(r.get("Observacion"), 500) or None,
        })

    ventas_por_id = {v["id"]: v for v in ventas}
    ids_ventas = set(ventas_por_id.keys())

    # ---------------- Detalles del año ----------------
    detalles = []
    for r in cur.execute("""
        SELECT d.IDDetalleVenta, d.IDVenta, d.Linea, d.IDArticulo, d.cod_producto,
               d.NombreArticulo, d.Cantidad, d.PrecioVentaPublico, d.PrecioUnidadMinima,
               d.pre_sinimpuesto, d.PorcentajeDescuento, d.PorcentajeIVA, d.EstadoRegistro
        FROM DetalleVenta d
        JOIN Venta v ON v.IDVenta = d.IDVenta
        WHERE v.Fecha >= ? AND v.Fecha < ?
        ORDER BY d.IDVenta, d.Linea, d.IDDetalleVenta
    """, (desde_txt, hasta_txt)):
        vid = entero(r["IDVenta"])
        if vid not in ids_ventas:
            continue
        aid = entero(r.get("IDArticulo"))
        cantidad = float(r.get("Cantidad") or 0)
        precio = r.get("PrecioVentaPublico")
        if not precio or float(precio) <= 0:
            precio = r.get("PrecioUnidadMinima")
        if not precio or float(precio) <= 0:
            precio = r.get("pre_sinimpuesto") or 0
        precio = float(precio or 0)
        desc = float(r.get("PorcentajeDescuento") or 0)
        total_linea = dec2(cantidad * precio * (1 - desc / 100.0))
        codigo = limpiar(r.get("cod_producto"), 60) or articulo_codigo.get(aid) or None
        nombre = limpiar(r.get("NombreArticulo"), 250) or articulo_nombre.get(aid) or "Producto"
        detalles.append({
            "venta_id": vid,
            "legacy_detalle_id": entero(r.get("IDDetalleVenta")),
            "linea": entero(r.get("Linea")),
            "legacy_articulo_id": aid,
            "product_id": None,
            "codigo": codigo,
            "nombre": nombre,
            "cantidad": round(cantidad, 2),
            "precio_unitario": round(precio, 4),
            "descuento_pct": round(desc, 2),
            "iva_pct": round(float(r.get("PorcentajeIVA") or 0), 2),
            "total_linea": total_linea,
            "estado_registro": limpiar(r.get("EstadoRegistro"), 2) or "A",
        })

    # ---------------- Pagos del año ----------------
    pagos = []
    pagos_por_venta = defaultdict(list)
    for r in cur.execute("""
        SELECT f.IDDetalleFormaPagoVenta, f.IDVenta, f.Linea, f.IDTipoCancelacion,
               f.Valor, f.cod_formapago, f.NumeroReferenciaPago, f.NumeroDocumentoPago,
               f.FechaCobroDocumentoPago, f.plazo_tiempo, f.unidad_tiempo
        FROM DetalleFormaPagoVenta f
        JOIN Venta v ON v.IDVenta = f.IDVenta
        WHERE v.Fecha >= ? AND v.Fecha < ?
        ORDER BY f.IDVenta, f.Linea, f.IDDetalleFormaPagoVenta
    """, (desde_txt, hasta_txt)):
        vid = entero(r["IDVenta"])
        if vid not in ids_ventas:
            continue
        tc_id = entero(r.get("IDTipoCancelacion"))
        if tc_id in MAPEO_FORMA_PAGO:
            forma, label = MAPEO_FORMA_PAGO[tc_id]
        else:
            info = tipos_cancelacion.get(tc_id) or {}
            label = info.get("descripcion") or f"Otro ({tc_id})" if tc_id else "Otro"
            forma = "otro"
        referencia = limpiar(r.get("NumeroReferenciaPago"), 100) or limpiar(r.get("NumeroDocumentoPago"), 100) or None
        plazo_txt = None
        try:
            if r.get("plazo_tiempo") and float(r.get("plazo_tiempo")) > 0 and r.get("unidad_tiempo"):
                plazo_txt = f"{int(float(r['plazo_tiempo']))} {limpiar(r['unidad_tiempo'], 20)}".strip()[:40]
        except (ValueError, TypeError):
            plazo_txt = None
        pago = {
            "venta_id": vid,
            "legacy_pago_id": entero(r.get("IDDetalleFormaPagoVenta")),
            "linea": entero(r.get("Linea")),
            "forma_pago": forma,
            "forma_pago_label": label[:100],
            "tipo_cancelacion_id": tc_id,
            "codigo_forma_pago": entero(r.get("cod_formapago")),
            "monto": dec2(r.get("Valor")),
            "referencia": referencia,
            "plazo_texto": plazo_txt,
            "fecha_pago": parse_fecha(r.get("FechaCobroDocumentoPago")),
        }
        pagos.append(pago)
        pagos_por_venta[vid].append(pago)

    # Forma de pago principal en la cabecera
    for v in ventas:
        lista = pagos_por_venta.get(v["id"], [])
        if not lista:
            v["forma_pago"] = ""
            v["forma_pago_label"] = "—"
            continue
        formas = []
        labels = []
        for p in lista:
            if p["forma_pago"] not in formas:
                formas.append(p["forma_pago"])
            if p["forma_pago_label"] not in labels:
                labels.append(p["forma_pago_label"])
        if len(formas) == 1:
            v["forma_pago"] = formas[0]
            v["forma_pago_label"] = labels[0][:60]
        else:
            v["forma_pago"] = "mixto"
            v["forma_pago_label"] = "Mixto"

    # ---------------- Resumen / controles ----------------
    def _agg(filtro=None):
        lista = [v for v in ventas if filtro(v)] if filtro else ventas
        return len(lista), round(sum(v["total"] for v in lista), 2)

    resumen = {
        "anio": anio,
        "ventas_total": len(ventas),
        "ventas_total_monto": round(sum(v["total"] for v in ventas), 2),
        "detalles_total": len(detalles),
        "pagos_total": len(pagos),
        "pagos_total_monto": round(sum(p["monto"] for p in pagos), 2),
    }
    for estado in ("activa", "anulada", "inactiva"):
        n, m = _agg(lambda v, e=estado: v["estado"] == e)
        resumen[f"ventas_{estado}"] = n
        resumen[f"ventas_{estado}_monto"] = m
    for doc in ("factura", "nota_venta"):
        n, m = _agg(lambda v, d=doc: v["documento"] == d and v["estado"] == "activa")
        resumen[f"activas_{doc}"] = n
        resumen[f"activas_{doc}_monto"] = m
    activas_ids = {v["id"] for v in ventas if v["estado"] == "activa"}
    resumen["detalles_activas"] = sum(1 for d in detalles if d["venta_id"] in activas_ids)
    resumen["pagos_activas"] = sum(1 for p in pagos if p["venta_id"] in activas_ids)
    resumen["pagos_activas_monto"] = round(sum(p["monto"] for p in pagos if p["venta_id"] in activas_ids), 2)
    por_ruc = {}
    for v in ventas:
        if v["documento"] != "factura" or not v["ruc_emisor"]:
            continue
        key = v["ruc_emisor"]
        d = por_ruc.setdefault(key, {
            "ruc": key, "nombre": v["emisor_nombre"],
            "activas": 0, "activas_monto": 0.0, "anuladas": 0, "anuladas_monto": 0.0,
        })
        if v["estado"] == "activa":
            d["activas"] += 1
            d["activas_monto"] = round(d["activas_monto"] + v["total"], 2)
        elif v["estado"] == "anulada":
            d["anuladas"] += 1
            d["anuladas_monto"] = round(d["anuladas_monto"] + v["total"], 2)
    resumen["por_ruc"] = sorted(por_ruc.values(), key=lambda x: -x["activas"])
    resumen["sin_ruc_notas_activas"] = sum(
        1 for v in ventas if v["estado"] == "activa" and v["documento"] == "nota_venta")

    con.close()
    return {"ventas": ventas, "detalles": detalles, "pagos": pagos, "resumen": resumen}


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

        # Mapas destino -> IDs de NovaSysT
        prod_map = {}
        for pid, sku in db.session.query(models.Product.product_id, models.Product.sku).all():
            if sku:
                prod_map[norm(sku)] = pid
        cli_ced = {}
        cli_nombre = {}
        for cid, ced, nombre in db.session.query(
                models.Customer.customer_id, models.Customer.cedula, models.Customer.full_name).all():
            if ced:
                cli_ced[norm(ced)] = cid
            if nombre:
                cli_nombre.setdefault(norm(nombre), cid)

        ventas = plan["ventas"]
        detalles = plan["detalles"]
        pagos = plan["pagos"]

        cli_match = 0
        for v in ventas:
            cid = None
            if v.get("cliente_identificacion"):
                cid = cli_ced.get(norm(v["cliente_identificacion"]))
            if not cid and v.get("cliente_nombre"):
                cid = cli_nombre.get(norm(v["cliente_nombre"]))
            v["customer_id"] = cid
            if cid:
                cli_match += 1

        prod_match = 0
        for d in detalles:
            pid = prod_map.get(norm(d["codigo"])) if d.get("codigo") else None
            d["product_id"] = pid
            if pid:
                prod_match += 1

        cambios = {
            "ventas_insertadas": 0, "detalles_insertados": 0, "pagos_insertados": 0,
            "ventas_eliminadas_previamente": 0,
            "clientes_vinculados": cli_match, "lineas_vinculadas_producto": prod_match,
        }

        # Reemplazo idempotente del año (o solo de los IDs del delta si se usa --desde)
        es_delta = bool(getattr(args, "desde", ""))
        if es_delta:
            ids_plan = [v["id"] for v in ventas]
            ids_previos = []
            for i in range(0, len(ids_plan), 5000):
                chunk = ids_plan[i:i + 5000]
                ids_previos.extend(r[0] for r in db.session.query(models.HistorialVenta.id).filter(
                    models.HistorialVenta.id.in_(chunk)).all())
        else:
            ids_previos = [r[0] for r in db.session.query(models.HistorialVenta.id).filter_by(anio=anio).all()]
        cambios["ventas_eliminadas_previamente"] = len(ids_previos)
        for i in range(0, len(ids_previos), 5000):
            chunk = ids_previos[i:i + 5000]
            db.session.execute(models.HistorialVentaPago.__table__.delete().where(
                models.HistorialVentaPago.venta_id.in_(chunk)))
            db.session.execute(models.HistorialVentaDetalle.__table__.delete().where(
                models.HistorialVentaDetalle.venta_id.in_(chunk)))
        for i in range(0, len(ids_previos), 5000):
            chunk = ids_previos[i:i + 5000]
            db.session.execute(models.HistorialVenta.__table__.delete().where(
                models.HistorialVenta.id.in_(chunk)))
        db.session.commit()
        print(f"  Reemplazo previo ({'delta por ID' if es_delta else 'año completo'}): {len(ids_previos)} venta(s) eliminadas", flush=True)

        # Insertar ventas
        for i in range(0, len(ventas), 1000):
            db.session.execute(models.HistorialVenta.__table__.insert(), ventas[i:i + 1000])
            db.session.commit()
            cambios["ventas_insertadas"] += len(ventas[i:i + 1000])
            print(f"  Ventas insertadas: {cambios['ventas_insertadas']}/{len(ventas)}", flush=True)

        # Insertar detalles
        for i in range(0, len(detalles), 2000):
            db.session.execute(models.HistorialVentaDetalle.__table__.insert(), detalles[i:i + 2000])
            db.session.commit()
            cambios["detalles_insertados"] += len(detalles[i:i + 2000])
            if (i // 2000) % 5 == 0:
                print(f"  Detalles insertados: {cambios['detalles_insertados']}/{len(detalles)}", flush=True)

        # Insertar pagos
        for i in range(0, len(pagos), 2000):
            db.session.execute(models.HistorialVentaPago.__table__.insert(), pagos[i:i + 2000])
            db.session.commit()
            cambios["pagos_insertados"] += len(pagos[i:i + 2000])
            if (i // 2000) % 5 == 0:
                print(f"  Pagos insertados: {cambios['pagos_insertados']}/{len(pagos)}", flush=True)

        # Validacion contra la base destino
        HV = models.HistorialVenta
        r = plan["resumen"]
        t_por_ruc = {}
        if es_delta:
            ids_val = [v["id"] for v in ventas]
            t_ventas = t_activas = t_anuladas = t_detalles = t_pagos = 0
            t_activas_monto = t_anuladas_monto = t_pagos_monto = 0.0
            for i in range(0, len(ids_val), 2000):
                chunk = ids_val[i:i + 2000]
                t_ventas += HV.query.filter(HV.id.in_(chunk)).count()
                a_n, a_m = db.session.query(
                    db.func.count(HV.id), db.func.coalesce(db.func.sum(HV.total), 0)
                ).filter(HV.id.in_(chunk), HV.estado == "activa").one()
                t_activas += int(a_n or 0); t_activas_monto += float(a_m or 0)
                an_n, an_m = db.session.query(
                    db.func.count(HV.id), db.func.coalesce(db.func.sum(HV.total), 0)
                ).filter(HV.id.in_(chunk), HV.estado == "anulada").one()
                t_anuladas += int(an_n or 0); t_anuladas_monto += float(an_m or 0)
                t_detalles += db.session.query(db.func.count(models.HistorialVentaDetalle.id)).filter(
                    models.HistorialVentaDetalle.venta_id.in_(chunk)).scalar() or 0
                p_n, p_m = db.session.query(
                    db.func.count(models.HistorialVentaPago.id),
                    db.func.coalesce(db.func.sum(models.HistorialVentaPago.monto), 0)
                ).filter(models.HistorialVentaPago.venta_id.in_(chunk)).one()
                t_pagos += int(p_n or 0); t_pagos_monto += float(p_m or 0)
                for ruc, n, monto in db.session.query(
                    HV.ruc_emisor, db.func.count(HV.id), db.func.coalesce(db.func.sum(HV.total), 0)
                ).filter(HV.id.in_(chunk), HV.estado == "activa", HV.documento == "factura",
                         HV.ruc_emisor.isnot(None)).group_by(HV.ruc_emisor).all():
                    d = t_por_ruc.setdefault(ruc, {"activas": 0, "activas_monto": 0.0})
                    d["activas"] += int(n or 0); d["activas_monto"] += float(monto or 0)
            t_activas_monto = round(t_activas_monto, 2)
            t_anuladas_monto = round(t_anuladas_monto, 2)
            t_pagos_monto = round(t_pagos_monto, 2)
            for d in t_por_ruc.values():
                d["activas_monto"] = round(d["activas_monto"], 2)
        else:
            t_ventas = HV.query.filter_by(anio=anio).count()
            t_activas, t_activas_monto = db.session.query(
                db.func.count(HV.id), db.func.coalesce(db.func.sum(HV.total), 0)
            ).filter(HV.anio == anio, HV.estado == "activa").one()
            t_anuladas, t_anuladas_monto = db.session.query(
                db.func.count(HV.id), db.func.coalesce(db.func.sum(HV.total), 0)
            ).filter(HV.anio == anio, HV.estado == "anulada").one()
            t_detalles = db.session.query(db.func.count(models.HistorialVentaDetalle.id)).join(
                HV, HV.id == models.HistorialVentaDetalle.venta_id).filter(HV.anio == anio).scalar()
            t_pagos, t_pagos_monto = db.session.query(
                db.func.count(models.HistorialVentaPago.id),
                db.func.coalesce(db.func.sum(models.HistorialVentaPago.monto), 0)
            ).join(HV, HV.id == models.HistorialVentaPago.venta_id).filter(HV.anio == anio).one()
            for ruc, n, monto in db.session.query(
                    HV.ruc_emisor, db.func.count(HV.id), db.func.coalesce(db.func.sum(HV.total), 0)
            ).filter(HV.anio == anio, HV.estado == "activa", HV.documento == "factura",
                     HV.ruc_emisor.isnot(None)).group_by(HV.ruc_emisor).all():
                t_por_ruc[ruc] = {"activas": int(n or 0), "activas_monto": round(float(monto or 0), 2)}

        faltantes = []
        if t_ventas != r["ventas_total"]:
            faltantes.append(f"ventas {t_ventas} != {r['ventas_total']}")
        if int(t_activas or 0) != r["ventas_activa"]:
            faltantes.append(f"activas {t_activas} != {r['ventas_activa']}")
        if abs(float(t_activas_monto or 0) - r["ventas_activa_monto"]) > 0.02:
            faltantes.append(f"monto activas {float(t_activas_monto):.2f} != {r['ventas_activa_monto']:.2f}")
        if int(t_anuladas or 0) != r["ventas_anulada"]:
            faltantes.append(f"anuladas {t_anuladas} != {r['ventas_anulada']}")
        if abs(float(t_anuladas_monto or 0) - r["ventas_anulada_monto"]) > 0.02:
            faltantes.append(f"monto anuladas {float(t_anuladas_monto):.2f} != {r['ventas_anulada_monto']:.2f}")
        if int(t_detalles or 0) != r["detalles_total"]:
            faltantes.append(f"detalles {t_detalles} != {r['detalles_total']}")
        if int(t_pagos or 0) != r["pagos_total"]:
            faltantes.append(f"pagos {t_pagos} != {r['pagos_total']}")
        if abs(float(t_pagos_monto or 0) - r["pagos_total_monto"]) > 0.02:
            faltantes.append(f"monto pagos {float(t_pagos_monto):.2f} != {r['pagos_total_monto']:.2f}")
        for e in r["por_ruc"]:
            t = t_por_ruc.get(e["ruc"], {"activas": 0, "activas_monto": 0.0})
            if t["activas"] != e["activas"] or abs(t["activas_monto"] - e["activas_monto"]) > 0.02:
                faltantes.append(f"RUC {e['ruc']}: {t} != {e['activas']}/{e['activas_monto']}")

        validacion = {
            "ok": not faltantes,
            "faltantes": faltantes,
            "ventas_target": t_ventas,
            "activas_target": int(t_activas or 0),
            "activas_monto_target": round(float(t_activas_monto or 0), 2),
            "anuladas_target": int(t_anuladas or 0),
            "anuladas_monto_target": round(float(t_anuladas_monto or 0), 2),
            "detalles_target": int(t_detalles or 0),
            "pagos_target": int(t_pagos or 0),
            "pagos_monto_target": round(float(t_pagos_monto or 0), 2),
            "por_ruc_target": t_por_ruc,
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

    log("Leyendo origen SISCOM (solo lectura)...")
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
        log("Aplicando historial en la base destino...")
        t1 = datetime.now()
        cambios, validacion = aplicar_plan(plan, args)
        log(f"Importacion aplicada en {(datetime.now() - t1).total_seconds():.1f}s")
        reporte["cambios"] = cambios
        reporte["validacion"] = validacion
    else:
        reporte["validacion"] = None

    r = plan["resumen"]
    log("")
    log("=== RESUMEN HISTORIAL SISCOM -> NOVASYST ===")
    log(f"Modo: {reporte['modo']} | Año: {r['anio']}")
    log(f"Ventas {r['anio']}: {r['ventas_total']} por ${r['ventas_total_monto']:,.2f}")
    log(f"  Activas: {r['ventas_activa']} por ${r['ventas_activa_monto']:,.2f}")
    log(f"  Anuladas: {r['ventas_anulada']} por ${r['ventas_anulada_monto']:,.2f}")
    log(f"  Inactivas: {r['ventas_inactiva']} por ${r['ventas_inactiva_monto']:,.2f}")
    log(f"  Facturas activas: {r['activas_factura']} por ${r['activas_factura_monto']:,.2f}")
    log(f"  Notas de venta activas: {r['activas_nota_venta']} por ${r['activas_nota_venta_monto']:,.2f}")
    for e in r["por_ruc"]:
        log(f"  RUC {e['ruc']} ({e['nombre']}): {e['activas']} activas por ${e['activas_monto']:,.2f} | "
            f"{e['anuladas']} anuladas por ${e['anuladas_monto']:,.2f}")
    log(f"Detalles: {r['detalles_total']} (activas: {r['detalles_activas']}) | "
        f"Pagos: {r['pagos_total']} por ${r['pagos_total_monto']:,.2f} "
        f"(activas: {r['pagos_activas']} por ${r['pagos_activas_monto']:,.2f})")
    if args.aplicar:
        c = reporte["cambios"]
        v = reporte["validacion"]
        log("")
        log("=== CAMBIOS APLICADOS ===")
        log(f"Ventas insertadas: {c['ventas_insertadas']} | Detalles: {c['detalles_insertados']} | Pagos: {c['pagos_insertados']}")
        log(f"Ventas previas reemplazadas: {c['ventas_eliminadas_previamente']} | "
            f"Clientes vinculados: {c['clientes_vinculados']} | Lineas vinculadas a producto: {c['lineas_vinculadas_producto']}")
        log(f"Validacion: {'OK' if v['ok'] else 'CON DIFERENCIAS'}")
        if not v["ok"]:
            log(f"  Faltantes: {v['faltantes']}")
    else:
        log("")
        log("MODO SIMULACION: no se escribio nada. Agregue --aplicar y --database-url para cargar en una base local.")

    ruta_reporte = args.reporte or os.path.join(
        tempfile.gettempdir(), f"reporte_importacion_siscom_historial_{args.anio}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
    Path(ruta_reporte).parent.mkdir(parents=True, exist_ok=True)
    with open(ruta_reporte, "w", encoding="utf-8") as f:
        json.dump(reporte, f, ensure_ascii=False, indent=2)
    log(f"Reporte guardado en: {ruta_reporte}")

    if args.aplicar and not reporte["validacion"]["ok"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()

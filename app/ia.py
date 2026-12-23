"""
Asistente de NovaSysT (solo lectura).

Puede funcionar de dos formas:
  - Con IA real: si hay AI_API_KEY configurada, usa un modelo compatible con
    OpenAI (OpenAI, DeepSeek, Groq, etc.) con "herramientas" para consultar
    ventas, stock, clientes, compras y caja.
  - Modo local (demo): sin clave, responde con reglas sencillas usando los
    mismos datos. Sirve para probar y para vender sin costo.

La IA NUNCA modifica datos: solo ejecuta consultas agregadas.
"""
import json
import re
import unicodedata
from datetime import date, datetime, time, timedelta
from decimal import Decimal

import requests
from flask import current_app

from app.dinero import redondear, como_float
from app.extensions import db
from app.models import (Sale, SaleDetail, Product, Customer, PurchaseInvoice,
                        Expense, User, Supplier, HistorialVenta, HistorialVentaDetalle,
                        HistorialCompra, HistorialCompraDetalle, SriConfig)
from app.utils import fecha_local

MAX_RONDAS = 3


# --------------------------------------------------------------------------
# Herramientas (consultas reales, solo lectura)
# --------------------------------------------------------------------------

def _fecha(valor, defecto):
    try:
        return datetime.strptime(str(valor)[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return defecto


def _rango(desde, hasta):
    hoy = fecha_local()
    hasta = _fecha(hasta, hoy)
    desde = _fecha(desde, hasta.replace(day=1))
    if hasta < desde:
        desde, hasta = hasta, desde
    return desde, hasta


def _dt_inicio(dia):
    return datetime.combine(dia, time.min)


def _dt_fin(dia):
    return datetime.combine(dia, time.max)


def resumen_ventas(desde=None, hasta=None):
    """Totales de ventas (sin proformas) en un rango de fechas."""
    ini, fin = _rango(desde, hasta)
    ventas = (Sale.query
              .filter(Sale.sale_date >= _dt_inicio(ini), Sale.sale_date <= _dt_fin(fin),
                      Sale.document_type != "proforma")
              .all())
    total = sum(float(v.total_amount or 0) for v in ventas)
    costo = sum(float(v.total_cost or 0) for v in ventas)
    return {
        "desde": ini.isoformat(), "hasta": fin.isoformat(),
        "facturas": len(ventas),
        "total_vendido": round(total, 2),
        "costo": round(costo, 2),
        "utilidad_bruta": round(total - costo, 2),
        "ticket_promedio": round(total / len(ventas), 2) if ventas else 0,
        "por_cobrar": round(sum(max(0, v.saldo_pendiente()) for v in ventas), 2),
    }


def productos_mas_vendidos(desde=None, hasta=None, limite=8):
    """Productos con más unidades vendidas en el período."""
    ini, fin = _rango(desde, hasta)
    filas = (db.session.query(SaleDetail.product_id, db.func.sum(SaleDetail.quantity))
             .join(Sale, Sale.sale_id == SaleDetail.sale_id)
             .filter(Sale.sale_date >= _dt_inicio(ini), Sale.sale_date <= _dt_fin(fin),
                     Sale.document_type != "proforma")
             .group_by(SaleDetail.product_id)
             .order_by(db.func.sum(SaleDetail.quantity).desc())
             .limit(max(1, min(int(limite or 8), 20))).all())
    resultado = []
    for product_id, unidades in filas:
        producto = Product.query.get(product_id)
        resultado.append({
            "producto": producto.name if producto else f"Producto {product_id}",
            "unidades": int(unidades or 0),
            "stock_actual": producto.total_stock() if producto else 0,
        })
    return {"desde": ini.isoformat(), "hasta": fin.isoformat(), "productos": resultado}


def productos_stock_bajo(limite=10):
    """Productos agotados o por debajo del stock mínimo."""
    limite = max(1, min(int(limite or 10), 30))
    productos = []
    for p in Product.query.filter_by(active=True).all():
        minimo = p.min_stock or 0
        if p.total_stock() <= max(minimo, 1):
            productos.append({
                "producto": p.name,
                "stock": p.total_stock(),
                "minimo": minimo,
                "codigo": p.barcode or p.sku or "",
            })
    productos.sort(key=lambda x: (x["stock"], x["producto"]))
    return {"cantidad": len(productos), "productos": productos[:limite]}


def saldo_clientes(limite=8):
    """Clientes con mayor saldo pendiente (ventas a crédito)."""
    pendientes = (Sale.query
                  .filter(Sale.payment_type == "credito", Sale.document_type != "proforma")
                  .all())
    por_cliente = {}
    total = 0.0
    hoy = fecha_local()
    for venta in pendientes:
        saldo = venta.saldo_pendiente()
        if saldo <= 0:
            continue
        cliente = venta.customer.full_name if venta.customer else "Sin cliente"
        datos = por_cliente.setdefault(cliente, {"cliente": cliente, "saldo": 0.0, "facturas": 0,
                                                 "vencidas": 0})
        datos["saldo"] += saldo
        datos["facturas"] += 1
        if venta.due_date and venta.due_date < hoy:
            datos["vencidas"] += 1
        total += saldo
    filas = sorted(por_cliente.values(), key=lambda x: x["saldo"], reverse=True)
    for fila in filas:
        fila["saldo"] = round(fila["saldo"], 2)
    return {"total_por_cobrar": round(total, 2), "clientes": filas[:max(1, min(int(limite or 8), 20))]}


def compras_pendientes(limite=8):
    """Facturas de compra con saldo pendiente y vencimientos."""
    hoy = fecha_local()
    facturas = (PurchaseInvoice.query
                .filter(PurchaseInvoice.status.in_(["pendiente", "vencido"]))
                .all())
    filas = []
    total = 0.0
    for f in facturas:
        saldo = f.saldo_pendiente()
        if saldo <= 0:
            continue
        total += saldo
        filas.append({
            "proveedor": f.supplier.name if f.supplier else "",
            "factura": f.invoice_number or f"#{f.invoice_id}",
            "saldo": round(saldo, 2),
            "vence": f.due_date.isoformat() if f.due_date else "",
            "vencida": bool(f.due_date and f.due_date < hoy),
        })
    filas.sort(key=lambda x: (not x["vencida"], x["vence"] or "9999"))
    return {"total_por_pagar": round(total, 2), "facturas": filas[:max(1, min(int(limite or 8), 30))]}


def gastos_resumen(desde=None, hasta=None):
    """Gastos por categoría en el período."""
    ini, fin = _rango(desde, hasta)
    filas = (db.session.query(Expense.category, db.func.sum(Expense.amount))
             .filter(Expense.expense_date >= ini, Expense.expense_date <= fin)
             .group_by(Expense.category).all())
    etiquetas = {"sueldos": "Sueldos", "luz": "Luz", "arriendo": "Arriendo", "agua": "Agua",
                 "internet": "Internet", "transporte": "Transporte", "otros": "Otros"}
    detalle = [{"categoria": etiquetas.get(c, c), "total": round(float(t or 0), 2)}
               for c, t in filas]
    detalle.sort(key=lambda x: x["total"], reverse=True)
    return {"desde": ini.isoformat(), "hasta": fin.isoformat(),
            "total": round(sum(d["total"] for d in detalle), 2), "categorias": detalle}


def caja_hoy():
    """Resumen de las cajas abiertas/cerradas de hoy."""
    from app.routes.cajas import _apertura_sugerida, _caja_de, _resumen_dia
    hoy = fecha_local()
    filas = []
    for usuario in User.query.filter(User.active.is_(True)).all():
        caja = _caja_de(usuario.user_id, hoy)
        apertura = float(caja.monto_apertura) if caja else _apertura_sugerida(usuario.user_id, hoy)
        cobros, gastos, _lista, esperado = _resumen_dia(usuario.user_id, hoy, apertura)
        cierre = float(caja.monto_cierre) if (caja and caja.monto_cierre is not None) else None
        filas.append({
            "usuario": usuario.full_name,
            "apertura": round(apertura, 2),
            "cobros_efectivo": cobros,
            "gastos": gastos,
            "esperado": esperado,
            "cierre": round(cierre, 2) if cierre is not None else None,
            "diferencia": round(cierre - esperado, 2) if cierre is not None else None,
        })
    return {"fecha": hoy.isoformat(), "cajas": filas}


def resumen_inventario():
    """Cantidad de productos, unidades y valor del inventario.

    Incluye productos archivados que aun conserven stock para no descuadrar
    el inventario al eliminar un producto del catalogo.
    """
    productos = [
        p for p in Product.query.all()
        if p.active or p.total_stock() > 0
    ]
    local = sum(int(p.current_stock or 0) for p in productos)
    matriz = sum(int(p.stock_matriz or 0) for p in productos)
    unidades = local + matriz
    costo = sum(p.total_stock() * float(p.cost_price or 0) for p in productos)
    venta = sum(p.total_stock() * float(p.sale_price or 0) for p in productos)
    sin_precio = sum(1 for p in productos if float(p.sale_price or 0) <= 0)
    sin_costo = sum(1 for p in productos if float(p.cost_price or 0) <= 0)
    activos = sum(1 for p in productos if p.active)
    return {
        "productos": len(productos),
        "activos": activos,
        "unidades": unidades,
        "bodega_local": local,
        "bodega_matriz": matriz,
        "valor_al_costo": round(costo, 2),
        "valor_a_venta": round(venta, 2),
        "sin_precio_venta": sin_precio,
        "sin_costo": sin_costo,
    }


def _anio_historial():
    return db.session.query(db.func.max(HistorialVenta.anio)).scalar() or 2026


def resumen_historial_ventas(anio=None, ruc=None):
    """Resumen de ventas historicas SISCOM (tablas separadas, multi-RUC)."""
    try:
        anio = int(anio) if anio else _anio_historial()
    except (TypeError, ValueError):
        anio = _anio_historial()
    HV = HistorialVenta
    filtros = [HV.anio == anio]
    ruc_txt = str(ruc or "").strip()
    if ruc_txt:
        if ruc_txt.lower() in ("sin_ruc", "sin ruc", "notas", "nota_venta"):
            filtros.append(HV.ruc_emisor.is_(None))
        else:
            filtros.append(HV.ruc_emisor == ruc_txt)

    def _agg(estado, extra=None):
        cond = filtros + [HV.estado == estado] + (extra or [])
        n, m = db.session.query(
            db.func.count(HV.id), db.func.coalesce(db.func.sum(HV.total), 0)
        ).filter(*cond).one()
        return int(n or 0), round(float(m or 0), 2)

    act_n, act_m = _agg("activa")
    anu_n, anu_m = _agg("anulada")
    ina_n, ina_m = _agg("inactiva")
    notas_n, notas_m = _agg("activa", [HV.documento == "nota_venta"])
    fact_n, fact_m = _agg("activa", [HV.documento == "factura"])
    por_ruc = []
    for ruc_e, nombre, n, m in db.session.query(
            HV.ruc_emisor, HV.emisor_nombre, db.func.count(HV.id),
            db.func.coalesce(db.func.sum(HV.total), 0)
    ).filter(*filtros, HV.estado == "activa", HV.documento == "factura",
             HV.ruc_emisor.isnot(None)).group_by(HV.ruc_emisor, HV.emisor_nombre).all():
        por_ruc.append({"ruc": ruc_e, "nombre": nombre or "", "ventas": int(n or 0),
                        "total": round(float(m or 0), 2)})
    return {
        "anio": anio, "ventas_activas": act_n, "total_activo": act_m,
        "ticket_promedio": round(act_m / act_n, 2) if act_n else 0.0,
        "anuladas": anu_n, "total_anulado": anu_m,
        "inactivas": ina_n, "total_inactivo": ina_m,
        "facturas": fact_n, "facturas_total": fact_m,
        "notas_venta": notas_n, "notas_total": notas_m,
        "por_ruc": sorted(por_ruc, key=lambda x: x["total"], reverse=True),
    }


def productos_mas_vendidos_historial(anio=None, limite=8, ruc=None):
    """Productos con mas unidades vendidas segun el historial SISCOM."""
    try:
        anio = int(anio) if anio else _anio_historial()
    except (TypeError, ValueError):
        anio = _anio_historial()
    limite = max(1, min(int(limite or 8), 20))
    HV, HD = HistorialVenta, HistorialVentaDetalle
    q = (db.session.query(HD.product_id, db.func.max(HD.nombre),
                          db.func.sum(HD.cantidad))
         .join(HV, HV.id == HD.venta_id)
         .filter(HV.estado == "activa", HV.anio == anio, HD.product_id.isnot(None)))
    ruc_txt = str(ruc or "").strip()
    if ruc_txt:
        if ruc_txt.lower() in ("sin_ruc", "sin ruc", "notas", "nota_venta"):
            q = q.filter(HV.ruc_emisor.is_(None))
        else:
            q = q.filter(HV.ruc_emisor == ruc_txt)
    filas = q.group_by(HD.product_id).order_by(db.func.sum(HD.cantidad).desc()).limit(limite).all()
    productos = []
    for pid, nombre_hist, uds in filas:
        p = db.session.get(Product, pid) if pid else None
        productos.append({
            "producto": p.name if p else (nombre_hist or f"Producto {pid}"),
            "unidades": int(round(float(uds or 0))),
            "stock_actual": p.total_stock() if p else 0,
            "codigo": (p.barcode or p.sku) if p else "",
        })
    return {"anio": anio, "productos": productos}


def pedidos_sugeridos_ia(periodo=90, cobertura=30, limite=10, proveedor=None):
    """Pedidos sugeridos usando stock actual + minimo/maximo + ventas SISCOM."""
    import math
    try:
        periodo = max(7, min(int(periodo or 90), 365))
    except (TypeError, ValueError):
        periodo = 90
    try:
        cobertura = max(7, min(int(cobertura or 30), 90))
    except (TypeError, ValueError):
        cobertura = 30
    limite = max(1, min(int(limite or 10), 20))
    HV, HD = HistorialVenta, HistorialVentaDetalle
    anio = _anio_historial()
    max_fecha = db.session.query(db.func.max(HV.fecha)).filter(
        HV.estado == "activa", HV.anio == anio).scalar()
    ref = max_fecha.date() if hasattr(max_fecha, "date") else fecha_local()
    inicio = ref - timedelta(days=periodo - 1)
    inicio_dt = datetime.combine(inicio, time.min)
    fin_dt = datetime.combine(ref + timedelta(days=1), time.min)
    ventas_map = {}
    for pid, uds in db.session.query(
            HD.product_id, db.func.sum(HD.cantidad)
    ).join(HV, HV.id == HD.venta_id).filter(
            HV.estado == "activa", HV.anio == anio,
            HV.fecha >= inicio_dt, HV.fecha < fin_dt,
            HD.product_id.isnot(None)).group_by(HD.product_id).all():
        ventas_map[pid] = float(uds or 0)

    q = Product.query.filter(Product.active.is_(True))
    if proveedor:
        like = f"%{proveedor}%"
        q = q.join(Supplier, Supplier.supplier_id == Product.supplier_id).filter(Supplier.name.ilike(like))
    grupos = {}
    total_unidades = 0
    total_costo = 0.0
    total_productos = 0
    for p in q.all():
        stock = int(p.current_stock or 0) + int(p.stock_matriz or 0)
        minimo = int(p.min_stock or 0)
        maximo = int(p.max_stock or 0)
        uds = ventas_map.get(p.product_id, 0.0)
        obj_min = max(maximo, minimo * 2) if (minimo > 0 or maximo > minimo) else 0
        obj_dem = math.ceil((uds / periodo) * cobertura) if uds > 0 else 0
        objetivo = max(obj_min, obj_dem)
        sugerido = max(0, objetivo - stock)
        bajo_min = minimo > 0 and stock <= minimo
        if sugerido <= 0 or not (uds > 0 or bajo_min):
            continue
        costo = float(p.cost_price or 0)
        subtotal = sugerido * costo
        prov = p.supplier.name if p.supplier else "Sin proveedor"
        d = grupos.setdefault(prov, {"proveedor": prov, "productos": 0, "unidades": 0,
                                     "costo_estimado": 0.0, "items": []})
        d["productos"] += 1
        d["unidades"] += sugerido
        d["costo_estimado"] = round(d["costo_estimado"] + subtotal, 2)
        d["items"].append({
            "producto": p.name, "codigo": p.sku or p.barcode or "",
            "stock": stock, "vendidos": int(round(uds)), "sugerido": sugerido,
            "costo": round(costo, 2), "subtotal": round(subtotal, 2),
        })
        total_unidades += sugerido
        total_costo += subtotal
        total_productos += 1
    lista_prov = sorted(grupos.values(), key=lambda x: (-x["costo_estimado"], -x["unidades"]))
    top_productos = []
    for g in lista_prov:
        for it in g["items"]:
            it["proveedor"] = g["proveedor"]
            top_productos.append(it)
    top_productos.sort(key=lambda x: (-x["subtotal"], -x["sugerido"], x["producto"]))
    return {
        "anio_historial": anio, "periodo_dias": periodo, "cobertura_dias": cobertura,
        "productos": total_productos, "unidades": total_unidades,
        "costo_estimado": round(total_costo, 2), "proveedores": len(lista_prov),
        "top_proveedores": [{k: v for k, v in g.items() if k != "items"} for g in lista_prov[:8]],
        "top_productos": top_productos[:limite],
    }


def resumen_historial_compras(anio=None):
    """Resumen de compras historicas SISCOM (tablas separadas)."""
    try:
        anio = int(anio) if anio else _anio_historial()
    except (TypeError, ValueError):
        anio = _anio_historial()
    HC = HistorialCompra
    def _agg(estado):
        n, m = db.session.query(
            db.func.count(HC.id), db.func.coalesce(db.func.sum(HC.total), 0)
        ).filter(HC.anio == anio, HC.estado == estado).one()
        return int(n or 0), round(float(m or 0), 2)
    act_n, act_m = _agg("activa")
    ina_n, ina_m = _agg("inactiva")
    saldo_act = db.session.query(db.func.coalesce(db.func.sum(HC.saldo), 0)).filter(
        HC.anio == anio, HC.estado == "activa").scalar() or 0
    saldo_tot = db.session.query(db.func.coalesce(db.func.sum(HC.saldo), 0)).filter(
        HC.anio == anio).scalar() or 0
    por_prov = []
    for nombre, n, m, s in db.session.query(
            HC.proveedor_nombre, db.func.count(HC.id), db.func.coalesce(db.func.sum(HC.total), 0),
            db.func.coalesce(db.func.sum(HC.saldo), 0)
    ).filter(HC.anio == anio, HC.estado == "activa").group_by(HC.proveedor_nombre).order_by(
            db.func.sum(HC.total).desc()).limit(8).all():
        por_prov.append({"proveedor": nombre or "—", "compras": int(n or 0),
                         "total": round(float(m or 0), 2), "saldo": round(float(s or 0), 2)})
    return {
        "anio": anio, "compras_activas": act_n, "total_activo": act_m,
        "inactivas": ina_n, "total_inactivo": ina_m,
        "saldo_activas": round(float(saldo_act), 2),
        "saldo_total": round(float(saldo_tot), 2),
        "por_proveedor": por_prov,
    }


def resumen_sri():
    """Emisores configurados y estado de facturas electronicas."""
    emisores = []
    for e in SriConfig.query.order_by(SriConfig.es_predeterminado.desc(), SriConfig.id).all():
        emisores.append({
            "alias": e.alias or e.nombre_comercial or e.razon_social or "",
            "ruc": e.ruc or "", "razon_social": e.razon_social or "",
            "serie": f"{e.establecimiento or '001'}-{e.punto_emision or '001'}",
            "ambiente": "Producción" if str(e.ambiente) == "2" else "Pruebas",
            "secuencial_sri": int(e.secuencial_sri or 1),
            "predeterminado": bool(e.es_predeterminado),
            "certificado": bool(e.cert_path),
        })
    estados = {}
    for estado, n in db.session.query(Sale.sri_status, db.func.count(Sale.sale_id)).filter(
            Sale.document_type == "factura").group_by(Sale.sri_status).all():
        estados[estado or "pendiente"] = int(n or 0)
    return {"emisores": emisores, "facturas_sri": estados}


HERRAMIENTAS = {
    "resumen_ventas": {
        "funcion": resumen_ventas,
        "descripcion": ("Totales de ventas de un período: facturas, total vendido, costo, "
                        "utilidad bruta, ticket promedio y saldo por cobrar."),
        "parametros": {
            "desde": {"type": "string", "description": "Fecha inicial AAAA-MM-DD"},
            "hasta": {"type": "string", "description": "Fecha final AAAA-MM-DD"},
        },
        "requeridos": [],
    },
    "productos_mas_vendidos": {
        "funcion": productos_mas_vendidos,
        "descripcion": "Productos con más unidades vendidas en un período.",
        "parametros": {
            "desde": {"type": "string"}, "hasta": {"type": "string"},
            "limite": {"type": "integer", "description": "Cantidad de productos (1-20)"},
        },
        "requeridos": [],
    },
    "productos_stock_bajo": {
        "funcion": productos_stock_bajo,
        "descripcion": "Productos agotados o por debajo del stock mínimo.",
        "parametros": {"limite": {"type": "integer"}},
        "requeridos": [],
    },
    "saldo_clientes": {
        "funcion": saldo_clientes,
        "descripcion": "Clientes con mayor deuda y total por cobrar.",
        "parametros": {"limite": {"type": "integer"}},
        "requeridos": [],
    },
    "compras_pendientes": {
        "funcion": compras_pendientes,
        "descripcion": "Facturas de proveedores con saldo pendiente o vencidas.",
        "parametros": {"limite": {"type": "integer"}},
        "requeridos": [],
    },
    "gastos_resumen": {
        "funcion": gastos_resumen,
        "descripcion": "Gastos agrupados por categoría en un período.",
        "parametros": {"desde": {"type": "string"}, "hasta": {"type": "string"}},
        "requeridos": [],
    },
    "caja_hoy": {
        "funcion": caja_hoy,
        "descripcion": "Apertura, cobros, gastos, esperado, cierre y diferencia de cada caja de hoy.",
        "parametros": {},
        "requeridos": [],
    },
    "resumen_inventario": {
        "funcion": resumen_inventario,
        "descripcion": "Cantidad de productos, unidades, stock por bodega (Local y Matriz) y valor del inventario.",
        "parametros": {},
        "requeridos": [],
    },
    "resumen_historial_ventas": {
        "funcion": resumen_historial_ventas,
        "descripcion": ("Resumen de ventas historicas SISCOM por año (por defecto 2026): ventas activas, "
                        "facturas por RUC/emisor, notas de venta, anuladas e inactivas. Usar para preguntas "
                        "sobre 2026, historial o SISCOM."),
        "parametros": {
            "anio": {"type": "integer", "description": "Año del historial, ej. 2026"},
            "ruc": {"type": "string", "description": "RUC emisor opcional (1803620234001 o 0919263608001)"},
        },
        "requeridos": [],
    },
    "productos_mas_vendidos_historial": {
        "funcion": productos_mas_vendidos_historial,
        "descripcion": "Productos con más unidades vendidas en el historial SISCOM (por año).",
        "parametros": {
            "anio": {"type": "integer"},
            "limite": {"type": "integer", "description": "Cantidad de productos (1-20)"},
            "ruc": {"type": "string"},
        },
        "requeridos": [],
    },
    "pedidos_sugeridos": {
        "funcion": pedidos_sugeridos_ia,
        "descripcion": ("Pedidos sugeridos a proveedores usando stock actual (Local + Matriz), stock "
                        "mínimo/máximo y ventas del historial SISCOM. Devuelve totales, proveedores y productos."),
        "parametros": {
            "periodo": {"type": "integer", "description": "Días de ventas a analizar (por defecto 90)"},
            "cobertura": {"type": "integer", "description": "Días de cobertura deseados (por defecto 30)"},
            "limite": {"type": "integer", "description": "Cantidad de productos de ejemplo (1-20)"},
            "proveedor": {"type": "string", "description": "Filtrar por nombre de proveedor (opcional)"},
        },
        "requeridos": [],
    },
    "resumen_historial_compras": {
        "funcion": resumen_historial_compras,
        "descripcion": "Resumen de compras historicas SISCOM por año: activas, inactivas, saldo por pagar y proveedores.",
        "parametros": {"anio": {"type": "integer"}},
        "requeridos": [],
    },
    "resumen_sri": {
        "funcion": resumen_sri,
        "descripcion": "Emisores SRI configurados (RUC, serie, ambiente, secuencial, certificado) y estado de facturas.",
        "parametros": {},
        "requeridos": [],
    },
}


def _esquema_herramientas_ia():
    return [{
        "type": "function",
        "function": {
            "name": nombre,
            "description": datos["descripcion"],
            "parameters": {
                "type": "object",
                "properties": datos["parametros"],
                "required": datos["requeridos"],
            },
        },
    } for nombre, datos in HERRAMIENTAS.items()]


def _ejecutar(nombre, argumentos):
    datos = HERRAMIENTAS.get(nombre)
    if not datos:
        return {"error": f"Herramienta desconocida: {nombre}"}
    limpios = {}
    for clave, valor in (argumentos or {}).items():
        if clave in datos["parametros"]:
            limpios[clave] = valor
    try:
        return datos["funcion"](**limpios)
    except Exception as error:  # noqa: BLE001
        return {"error": f"No se pudo consultar: {error}"}


# --------------------------------------------------------------------------
# IA real (compatible OpenAI)
# --------------------------------------------------------------------------

def _instrucciones(conocimiento=None, ejemplos=None):
    hoy = fecha_local()
    base = (
        "Eres MEGAN, la asistente de NovaSysT, un sistema de facturación e inventario de Ecuador. "
        "Respondes en español, claro y breve, con montos en dólares (USD). "
        "SIEMPRE usa las herramientas para obtener datos reales; nunca inventes cifras. "
        "Si una consulta no se puede responder con las herramientas, dilo y sugiere qué sí puedes hacer. "
        "No muestres datos personales innecesarios (cédulas, teléfonos). "
        "Tienes ventas operativas nuevas de NovaSysT y también el historial SISCOM 2026 en tablas "
        "separadas (con multi-RUC: 1803620234001 Irma y 0919263608001 Santiago). "
        "Para preguntas sobre 2026, historial o SISCOM usa resumen_historial_ventas, "
        "productos_mas_vendidos_historial o resumen_historial_compras. "
        "Para 'qué debo pedir' o 'pedido sugerido' usa pedidos_sugeridos (stock actual + ventas SISCOM). "
        "Si las ventas nuevas de NovaSysT aún no tienen registros, dilo y muestra el historial SISCOM si aplica. "
        f"Hoy es {hoy.isoformat()}. Para 'hoy' usa desde=hasta={hoy.isoformat()}; "
        "para 'este mes' usa desde el día 1 del mes; para 'la semana' los últimos 7 días. "
        "Si el usuario no indica período, asume el mes en curso. "
        "Presenta los resultados con viñetas cortas y el total al final."
    )
    if conocimiento:
        base += ("\n\nRespuestas aprobadas por el negocio (úsalas si la pregunta se relaciona):\n"
                 + "\n".join(f"- P: {c.pregunta}\n  R: {c.respuesta}" for c in conocimiento))
    if ejemplos:
        base += ("\n\nEjemplos de respuestas que el usuario marcó como útiles:\n"
                 + "\n".join(f"- P: {p}\n  R: {r}" for p, r in ejemplos))
    return base


def _ia_disponible():
    return bool(current_app.config.get("AI_API_KEY"))


def _consultar_ia(pregunta, conocimiento=None, ejemplos=None):
    base = current_app.config["AI_BASE_URL"].rstrip("/")
    modelo = current_app.config["AI_MODEL"]
    clave = current_app.config["AI_API_KEY"]
    max_tokens = int(current_app.config.get("AI_MAX_TOKENS", 700))

    mensajes = [
        {"role": "system", "content": _instrucciones(conocimiento, ejemplos)},
        {"role": "user", "content": pregunta},
    ]
    usadas = []
    for _ in range(MAX_RONDAS):
        respuesta = requests.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {clave}", "Content-Type": "application/json"},
            json={
                "model": modelo,
                "messages": mensajes,
                "tools": _esquema_herramientas_ia(),
                "tool_choice": "auto",
                "temperature": 0.2,
                "max_tokens": max_tokens,
            },
            timeout=40,
        )
        respuesta.raise_for_status()
        datos = respuesta.json()
        mensaje = datos["choices"][0]["message"]
        llamadas = mensaje.get("tool_calls") or []
        if not llamadas:
            return (mensaje.get("content") or "").strip(), usadas

        mensajes.append({
            "role": "assistant",
            "content": mensaje.get("content") or "",
            "tool_calls": llamadas,
        })
        for llamada in llamadas:
            nombre = llamada["function"]["name"]
            try:
                argumentos = json.loads(llamada["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                argumentos = {}
            resultado = _ejecutar(nombre, argumentos)
            usadas.append(nombre)
            mensajes.append({
                "role": "tool",
                "tool_call_id": llamada["id"],
                "content": json.dumps(resultado, ensure_ascii=False, default=str),
            })
    return "La consulta era muy amplia. Intenta con algo más específico, por ejemplo: «ventas de hoy».", usadas


# --------------------------------------------------------------------------
# Modo local (sin IA externa)
# --------------------------------------------------------------------------

def _sin_tildes(texto):
    s = unicodedata.normalize("NFKD", str(texto or "").lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def _dinero(valor):
    return f"${valor:,.2f}"


def _periodo(texto):
    hoy = fecha_local()
    if "ayer" in texto:
        ayer = hoy - timedelta(days=1)
        return ayer, ayer, "ayer"
    if "semana" in texto:
        return hoy - timedelta(days=6), hoy, "los últimos 7 días"
    if "mes" in texto:
        return hoy.replace(day=1), hoy, "este mes"
    return hoy, hoy, "hoy"


def _buscar_producto_demo(pregunta):
    """Responde precio/stock de un producto del catálogo (modo local)."""
    from app.models import Product

    texto = _sin_tildes(pregunta)
    disparadores = ["precio", "cuesta", "vale", "cuanto esta", "stock", "tiene",
                    "tienes", "hay", "disponible"]
    if not any(k in texto for k in disparadores):
        return None
    if any(k in texto for k in ["agot", "bajo", "reponer", "mas vendido"]):
        return None

    limpio = re.sub(r"[^a-z0-9ñ ]+", " ", texto)
    ignorar = {"precio", "precios", "cuesta", "cuestan", "vale", "valen", "valor",
               "stock", "tiene", "tienes", "tienen", "hay", "disponible", "disponibles",
               "producto", "productos", "cuanto", "cuanta", "del", "de", "la", "el",
               "los", "las", "un", "una", "me", "dime", "dice", "por", "favor",
               "quisiera", "saber", "cual", "es"}
    palabras = [p for p in limpio.split() if p not in ignorar and len(p) > 1]
    if not palabras:
        return None

    termino = " ".join(palabras)
    termino_n = normalizar_pregunta(termino)
    if len(termino_n) < 2:
        return None

    candidatos = []
    for producto in Product.query.filter_by(active=True).all():
        nombre = normalizar_pregunta(producto.name)
        codigos = {str(producto.barcode or "").lower(), str(producto.sku or "").lower()}
        if (termino.lower() in codigos
                or termino_n in nombre
                or all(p in nombre for p in termino_n.split())):
            candidatos.append(producto)
        if len(candidatos) >= 5:
            break

    if not candidatos:
        return None

    def linea(producto):
        precio = float(producto.sale_price or 0)
        precio_txt = f"${precio:,.2f}" if precio > 0 else "sin precio de venta"
        codigo = producto.barcode or producto.sku or ""
        return (f"• {producto.name}: {precio_txt} · stock {producto.total_stock()} "
                f"(Local {int(producto.current_stock or 0)} / Matriz {int(producto.stock_matriz or 0)})"
                + (f" · código {codigo}" if codigo else ""))

    if len(candidatos) == 1:
        producto = candidatos[0]
        precio = float(producto.sale_price or 0)
        stock_txt = (f"{producto.total_stock()} unidad(es) en stock "
                     f"(Bodega Local: {int(producto.current_stock or 0)}, "
                     f"Bodega Matriz: {int(producto.stock_matriz or 0)})")
        if "stock" in texto or "hay" in texto or "disponible" in texto:
            return (f"{producto.name}: hay {stock_txt}. "
                    f"Precio: ${precio:,.2f}." if precio > 0
                    else f"{producto.name}: hay {stock_txt}, pero no tiene precio de venta.")
        if precio > 0:
            return f"{producto.name} cuesta ${precio:,.2f}. Stock disponible: {stock_txt}."
        return f"{producto.name} todavía no tiene precio de venta asignado."

    return "Encontré estos productos:\n" + "\n".join(linea(p) for p in candidatos[:5])


def _ruc_mencionado(texto):
    t = (texto or "").lower()
    if "1803620234001" in t or "irma" in t:
        return "1803620234001"
    if "0919263608001" in t or "santiago" in t:
        return "0919263608001"
    if "nota de venta" in t or "notas de venta" in t or "sin ruc" in t:
        return "sin_ruc"
    return None


def _texto_hist_ventas(datos):
    lineas = [
        f"Historial SISCOM {datos['anio']}:",
        f"• Ventas activas: {datos['ventas_activas']} por {_dinero(datos['total_activo'])} "
        f"(ticket promedio {_dinero(datos['ticket_promedio'])})",
        f"• Facturas activas: {datos['facturas']} por {_dinero(datos['facturas_total'])}",
        f"• Notas de venta activas: {datos['notas_venta']} por {_dinero(datos['notas_total'])}",
    ]
    for r in datos["por_ruc"]:
        lineas.append(f"   - RUC {r['ruc']} ({r['nombre']}): {r['ventas']} facturas por {_dinero(r['total'])}")
    lineas.append(f"• Anuladas: {datos['anuladas']} por {_dinero(datos['total_anulado'])} | "
                  f"Inactivas: {datos['inactivas']} por {_dinero(datos['total_inactivo'])}")
    return "\n".join(lineas)


def _texto_hist_compras(datos):
    lineas = [
        f"Historial de compras SISCOM {datos['anio']}:",
        f"• Compras activas: {datos['compras_activas']} por {_dinero(datos['total_activo'])}",
        f"• Saldo por pagar (activas): {_dinero(datos['saldo_activas'])} | "
        f"Saldo total: {_dinero(datos['saldo_total'])}",
        f"• Inactivas: {datos['inactivas']} por {_dinero(datos['total_inactivo'])}",
    ]
    if datos["por_proveedor"]:
        lineas.append("Principales proveedores:")
        for p in datos["por_proveedor"][:5]:
            lineas.append(f"   - {p['proveedor']}: {_dinero(p['total'])} ({p['compras']} compras, saldo {_dinero(p['saldo'])})")
    return "\n".join(lineas)


def _demo(pregunta):
    texto = _sin_tildes(pregunta)
    hoy = fecha_local()

    if any(k in texto for k in ["como te llamas", "quien eres", "tu nombre"]):
        return ("Soy MEGAN, la asistente de NovaSysT. Te ayudo a revisar ventas, stock, "
                "clientes, compras, caja, historial SISCOM y uso del sistema.")

    if any(k in texto for k in ["gracias", "muchas gracias"]):
        return "¡Con gusto! Si necesitas otra cosa, aquí estoy."

    producto = _buscar_producto_demo(pregunta)
    if producto:
        return producto

    # --- SRI / emisores ---
    if any(k in texto for k in ["emisor", "emisores", "secuencial", "facturacion electronica",
                                "factura electronica", "estado sri", "como esta el sri",
                                "configuracion sri", "facturas sri"]):
        datos = resumen_sri()
        if not datos["emisores"]:
            return "No hay emisores SRI configurados todavía."
        lineas = ["Emisores SRI configurados:"]
        for e in datos["emisores"]:
            pred = " (predeterminado)" if e["predeterminado"] else ""
            cert = "certificado cargado" if e["certificado"] else "SIN certificado"
            lineas.append(f"• {e['alias']} — RUC {e['ruc']} · serie {e['serie']} · {e['ambiente']} · "
                          f"próximo secuencial {e['secuencial_sri']} · {cert}{pred}")
        estados = datos["facturas_sri"]
        if estados:
            lineas.append("Facturas electrónicas registradas: " +
                          ", ".join(f"{k}: {v}" for k, v in estados.items()))
        return "\n".join(lineas)

    # --- Pedidos sugeridos / reposición (stock + historial SISCOM) ---
    if any(k in texto for k in ["pedido sugerido", "pedidos sugeridos", "debo pedir", "debo comprar",
                                "que pedir", "que comprar", "productos pedir", "productos comprar",
                                "que productos debo", "que producto debo", "reponer", "por agotarse",
                                "agotarse", "sugerencia de compra", "sugeridos", "pedido por proveedor"]):
        datos = pedidos_sugeridos_ia(90, 30, 8)
        if not datos["productos"]:
            return "No hay productos por reponer con el stock y las ventas actuales."
        lineas = [
            f"Pedidos sugeridos (stock actual + ventas SISCOM {datos['anio_historial']}, "
            f"últimos {datos['periodo_dias']} días, cobertura {datos['cobertura_dias']} días):",
            f"• {datos['productos']} producto(s) en {datos['proveedores']} proveedor(es) · "
            f"{datos['unidades']} unidades · costo estimado {_dinero(datos['costo_estimado'])}",
        ]
        if datos["top_proveedores"]:
            lineas.append("Proveedores principales:")
            for g in datos["top_proveedores"][:5]:
                lineas.append(f"   - {g['proveedor']}: {g['productos']} productos, "
                              f"{g['unidades']} uds, {_dinero(g['costo_estimado'])}")
        if datos["top_productos"]:
            lineas.append("Productos sugeridos:")
            for it in datos["top_productos"][:5]:
                lineas.append(f"   - {it['producto']}: pedir {it['sugerido']} "
                              f"(stock {it['stock']}, vendidos {it['vendidos']}, {it['proveedor']})")
        return "\n".join(lineas)

    # --- Más vendidos ---
    if any(k in texto for k in ["mas vendido", "rotacion", "top", "se vende"]):
        if any(k in texto for k in ["historial", "siscom", "2026"]):
            datos = productos_mas_vendidos_historial(limite=5, ruc=_ruc_mencionado(texto))
            if not datos["productos"]:
                return f"No hay ventas en el historial SISCOM {datos['anio']}."
            lineas = [f"• {p['producto']}: {p['unidades']} unidades (stock actual {p['stock_actual']})"
                      for p in datos["productos"]]
            return f"Productos más vendidos del historial SISCOM {datos['anio']}:\n" + "\n".join(lineas)
        desde, hasta, etiqueta = _periodo(texto)
        datos = productos_mas_vendidos(desde.isoformat(), hasta.isoformat(), 5)
        if not datos["productos"]:
            hist = productos_mas_vendidos_historial(limite=5)
            if hist["productos"]:
                lineas = [f"• {p['producto']}: {p['unidades']} unidades (stock actual {p['stock_actual']})"
                          for p in hist["productos"]]
                return (f"En las ventas nuevas de NovaSysT no hay registros {etiqueta}. "
                        f"Según el historial SISCOM {hist['anio']}:\n" + "\n".join(lineas))
            return f"No hay ventas registradas {etiqueta}."
        lineas = [f"• {p['producto']}: {p['unidades']} unidades (stock {p['stock_actual']})"
                  for p in datos["productos"]]
        return f"Productos más vendidos {etiqueta}:\n" + "\n".join(lineas)

    # --- Historial SISCOM (ventas) ---
    if any(k in texto for k in ["historial", "siscom"]) and any(
            k in texto for k in ["venta", "vendi", "factur", "ingreso", "vendido"]):
        return _texto_hist_ventas(resumen_historial_ventas(ruc=_ruc_mencionado(texto)))

    # --- Inventario / stock bajo ---
    if any(k in texto for k in ["stock", "agot", "reponer", "bajo", "comprar", "inventario", "bodega"]):
        if ("inventario" in texto or "bodega local" in texto or "bodega matriz" in texto
                or "bodegas" in texto or "cuanto stock hay" in texto or "stock total" in texto) and not any(
                k in texto for k in ["agot", "bajo", "reponer", "mas vendido"]):
            inv = resumen_inventario()
            return (f"Inventario: {inv['productos']} productos ({inv['activos']} activos), "
                    f"{inv['unidades']} unidades (Local {inv['bodega_local']} / Matriz {inv['bodega_matriz']}).\n"
                    f"• Valor al costo: {_dinero(inv['valor_al_costo'])}\n"
                    f"• Valor a la venta: {_dinero(inv['valor_a_venta'])}\n"
                    f"• Sin precio de venta: {inv['sin_precio_venta']} · Sin costo: {inv['sin_costo']}")
        datos = productos_stock_bajo(8)
        if not datos["productos"]:
            return "No hay productos agotados ni por debajo del stock mínimo."
        lineas = [f"• {p['producto']}: {p['stock']} (mínimo {p['minimo']})" for p in datos["productos"]]
        return (f"{datos['cantidad']} producto(s) están en o bajo el stock mínimo:\n" + "\n".join(lineas) +
                "\nPara ver pedidos sugeridos con ventas SISCOM pregunta: «¿Qué productos debo pedir?».")

    # --- Clientes ---
    if any(k in texto for k in ["debe", "deuda", "cobrar", "cartera", "cliente"]):
        datos = saldo_clientes(8)
        if not datos["clientes"]:
            return "No hay saldos pendientes de clientes en NovaSysT."
        lineas = [f"• {c['cliente']}: {_dinero(c['saldo'])} ({c['facturas']} factura(s))"
                  for c in datos["clientes"]]
        return (f"Total por cobrar: {_dinero(datos['total_por_cobrar'])}\n" + "\n".join(lineas))

    # --- Compras / proveedores ---
    if any(k in texto for k in ["proveedor", "pagar", "compra", "debo", "compras", "compro",
                                "compraron", "comprado", "adquisicion"]):
        if any(k in texto for k in ["historial", "siscom", "2026", "historic"]):
            return _texto_hist_compras(resumen_historial_compras())
        datos = compras_pendientes(8)
        if not datos["facturas"]:
            hist = resumen_historial_compras()
            if hist["saldo_total"] > 0:
                return (f"No hay facturas de proveedores pendientes en NovaSysT.\n" +
                        _texto_hist_compras(hist))
            return "No hay facturas de proveedores pendientes de pago."
        lineas = [f"• {f['proveedor']} — {f['factura']}: {_dinero(f['saldo'])}"
                  + (" (VENCIDA)" if f["vencida"] else "")
                  for f in datos["facturas"]]
        return (f"Total por pagar: {_dinero(datos['total_por_pagar'])}\n" + "\n".join(lineas))

    if "gast" in texto:
        desde, hasta, etiqueta = _periodo(texto)
        datos = gastos_resumen(desde.isoformat(), hasta.isoformat())
        if not datos["categorias"]:
            return f"No hay gastos registrados {etiqueta}."
        lineas = [f"• {c['categoria']}: {_dinero(c['total'])}" for c in datos["categorias"]]
        return f"Gastos {etiqueta} (total {_dinero(datos['total'])}):\n" + "\n".join(lineas)

    if "caja" in texto:
        datos = caja_hoy()
        if not datos["cajas"]:
            return "No hay usuarios activos para mostrar cajas."
        lineas = []
        for c in datos["cajas"]:
            estado = ("cerrada, diferencia " + _dinero(c["diferencia"])) if c["cierre"] is not None else "abierta"
            lineas.append(f"• {c['usuario']}: apertura {_dinero(c['apertura'])}, "
                          f"cobros {_dinero(c['cobros_efectivo'])}, gastos {_dinero(c['gastos'])}, "
                          f"esperado {_dinero(c['esperado'])} ({estado})")
        return f"Caja de hoy ({datos['fecha']}):\n" + "\n".join(lineas)

    if any(k in texto for k in ["vendi", "venta", "vendido", "factur", "ingreso", "utilidad", "ganancia"]):
        if any(k in texto for k in ["historial", "siscom", "2026"]):
            return _texto_hist_ventas(resumen_historial_ventas(ruc=_ruc_mencionado(texto)))
        desde, hasta, etiqueta = _periodo(texto)
        datos = resumen_ventas(desde.isoformat(), hasta.isoformat())
        if not datos["facturas"]:
            hist = resumen_historial_ventas()
            if hist["ventas_activas"] > 0:
                return (f"En las ventas nuevas de NovaSysT no hay registros {etiqueta}.\n" +
                        _texto_hist_ventas(hist))
            return f"No hay ventas registradas {etiqueta}."
        return (f"Ventas {etiqueta}: {datos['facturas']} factura(s) por {_dinero(datos['total_vendido'])}.\n"
                f"• Costo: {_dinero(datos['costo'])}\n"
                f"• Utilidad bruta: {_dinero(datos['utilidad_bruta'])}\n"
                f"• Ticket promedio: {_dinero(datos['ticket_promedio'])}\n"
                f"• Por cobrar: {_dinero(datos['por_cobrar'])}")

    return (
        "Soy MEGAN. Puedo responder con tus datos reales, por ejemplo:\n"
        "• ¿Cuánto vendí hoy?\n"
        "• ¿Cuánto se vendió en 2026 en SISCOM?\n"
        "• ¿Qué productos debo pedir?\n"
        "• ¿Cuáles son los productos más vendidos del historial SISCOM?\n"
        "• ¿Cuánto debo a proveedores?\n"
        "• ¿Cómo va la caja de hoy?\n"
        "• ¿Cómo están los emisores SRI?\n"
        "• ¿Cuánto stock hay en Bodega Local y Matriz?"
    )


# --------------------------------------------------------------------------
# Aprendizaje: respuestas aprobadas por el negocio
# --------------------------------------------------------------------------

_STOPWORDS = {
    "de", "la", "que", "el", "en", "y", "a", "los", "se", "del", "las", "un", "por",
    "con", "no", "una", "su", "para", "es", "al", "lo", "como", "mas", "pero", "sus",
    "le", "ya", "o", "este", "si", "porque", "esta", "entre", "cuando", "muy", "sin",
    "sobre", "tambien", "me", "hasta", "hay", "donde", "quien", "desde", "todo", "nos",
    "durante", "todos", "uno", "les", "ni", "contra", "otros", "ese", "eso", "ante",
    "ellos", "esto", "mi", "mis", "tu", "tus", "te", "ti", "yo", "otro", "otra", "esa",
    "estos", "mucho", "quienes", "cual", "poco", "ella", "estar", "estas", "algo",
    "nosotros", "vosotros", "les", "cuales", "cuanto", "cuanta", "cuantos", "cuantas",
}


def normalizar_pregunta(texto):
    s = _sin_tildes(texto or "")
    s = re.sub(r"[^a-z0-9ñ]+", " ", s)
    return " ".join(s.split())


def _tokens(texto):
    return {p for p in normalizar_pregunta(texto).split() if len(p) > 2 and p not in _STOPWORDS}


def buscar_conocimiento(pregunta, limite=3):
    """Devuelve [(puntaje, conocimiento)] de lo que el negocio ya enseñó."""
    from app.models import AsistenteConocimiento

    entradas = AsistenteConocimiento.query.filter_by(activo=True).all()
    if not entradas:
        return []
    normal = normalizar_pregunta(pregunta)
    tokens = _tokens(pregunta)
    if not normal:
        return []
    # Palabras demasiado generales: solas no deben decidir la respuesta.
    genericas = {"factura", "compra", "venta", "stock", "caja", "cliente", "producto",
                 "precio", "pago", "sistema", "empresa", "ayuda"}
    resultados = []
    for entrada in entradas:
        if normalizar_pregunta(entrada.pregunta) == normal:
            resultados.append((1.0, entrada))
            continue
        otros = _tokens(entrada.pregunta)
        if not otros:
            continue
        comunes = tokens & otros
        if len(tokens) == 1:
            unico = next(iter(tokens))
            cortas = unico in {"ruc", "iva", "sri", "pin", "pos"}
            if unico in otros and (len(unico) >= 4 or cortas) and unico not in genericas:
                resultados.append((0.9, entrada))
            continue
        puntaje = len(comunes) / max(1, len(tokens))
        if len(tokens) >= 2 and len(comunes) >= 2 and puntaje >= 0.6:
            resultados.append((puntaje, entrada))
    resultados.sort(key=lambda x: x[0], reverse=True)
    return resultados[:limite]


def ejemplos_utiles(limite=4):
    from app.models import AsistenteConversacion
    filas = (AsistenteConversacion.query
             .filter(AsistenteConversacion.util.is_(True))
             .order_by(AsistenteConversacion.created_at.desc())
             .limit(limite).all())
    return [(f.pregunta, f.respuesta) for f in filas if f.respuesta]


# --------------------------------------------------------------------------
# Punto de entrada
# --------------------------------------------------------------------------

def responder(pregunta):
    """Devuelve {respuesta, modo, herramientas}."""
    pregunta = (pregunta or "").strip()

    aprendidas = buscar_conocimiento(pregunta)
    if aprendidas and aprendidas[0][0] >= 0.85:
        entrada = aprendidas[0][1]
        return {
            "respuesta": entrada.respuesta,
            "modo": "aprendido",
            "herramientas": [],
            "conocimiento_id": entrada.id,
        }

    if _ia_disponible():
        try:
            contexto = [entrada for _puntaje, entrada in aprendidas]
            texto, usadas = _consultar_ia(pregunta, contexto, ejemplos_utiles())
            if texto:
                return {"respuesta": texto, "modo": "ia", "herramientas": usadas}
        except Exception as error:  # noqa: BLE001
            current_app.logger.warning("MEGAN no pudo usar la IA externa: %s", error)
            return {
                "respuesta": _demo(pregunta) + "\n\n(La IA externa no respondió; usé el modo local.)",
                "modo": "demo",
                "herramientas": [],
            }
    return {"respuesta": _demo(pregunta), "modo": "demo", "herramientas": []}


def usados_hoy(user_id):
    from app.models import AuditLog
    inicio = _dt_inicio(fecha_local())
    try:
        return (AuditLog.query
                .filter(AuditLog.user_id == user_id, AuditLog.accion == "ia_consulta",
                        AuditLog.created_at >= inicio)
                .count())
    except Exception:  # noqa: BLE001
        return 0

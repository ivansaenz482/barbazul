#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Importador SISCOM -> NovaSysT (Fase 1: catalogos y maestros).

Lee la base SQLite exportada del paquete de migracion SISCOM (solo lectura) y
carga/actualiza en NovaSysT: categorias, proveedores, vendedores, clientes y
productos (con precios, costo y stock por bodega local/matriz).

Por defecto corre en MODO SIMULACION: no escribe nada y solo muestra/guarda un
reporte con los totales que se cargarian. Para aplicar los cambios se debe
pasar --aplicar y una base destino SQLite (o autorizar explicitamente MySQL).

Uso local de prueba:
  python herramientas/importar_siscom.py
  python herramientas/importar_siscom.py --aplicar --database-url sqlite:///C:/ruta/local.db

Historial de ventas/compras NO se importa en esta fase: primero deben definirse
las decisiones de negocio (series SRI, ventas anuladas, saldos, etc.).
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
RUC_PROPIOS = {"1803620234001", "0919263608001"}
PLACEHOLDER_IDS = {"9999999999", "9999999999999"}
EMAIL_BASURA = {"ninguno", "no", "n/a", "na", "ninguna", "-", "0"}
TEL_BASURA = {"ninguno", "no", "n/a", "na", "ninguna", "-", "0"}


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


def limpiar_email(valor):
    s = limpiar(valor, 100)
    if not s or s.lower() in EMAIL_BASURA or "@" not in s:
        return None
    return s.lower()


def limpiar_telefono(valor):
    s = limpiar(valor, 20)
    if not s or s.lower() in TEL_BASURA:
        return None
    digitos = re.sub(r"\D", "", s)
    if digitos and len(set(digitos)) == 1:  # ej. 999999
        return None
    return s


def plazo_enum(valor):
    try:
        dias = int(float(valor or 0))
    except (ValueError, TypeError):
        dias = 0
    if dias <= 0:
        return "0"
    if dias <= 30:
        return "30"
    if dias <= 60:
        return "60"
    return "90"


def nombre_persona(p):
    n = limpiar(" ".join(x for x in [p.get("Nombres"), p.get("Apellidos")] if x), 150)
    return n


def parsear_args():
    ap = argparse.ArgumentParser(description="Importador SISCOM -> NovaSysT (fase 1: catalogos y maestros)")
    ap.add_argument("--origen", default=ORIGEN_POR_DEFECTO, help="SQLite exportado de SISCOM")
    ap.add_argument("--aplicar", action="store_true", help="Escribe en la base destino (sin esto solo simula)")
    ap.add_argument("--database-url", default="", help="Destino SQLAlchemy. Ej: sqlite:///C:/temp/novasyst.db")
    ap.add_argument("--permitir-produccion", action="store_true",
                    help="Permite escribir en una base que no sea SQLite local")
    ap.add_argument("--clientes-eventuales", choices=["ninguno", "recurrentes", "todos"], default="recurrentes",
                    help="Que ClienteEventual de SISCOM importar (default: recurrentes)")
    ap.add_argument("--min-ventas-evento", type=int, default=2,
                    help="Con recurrentes: minimo de ventas para importar un cliente eventual (ademas de RUC 13 digitos)")
    ap.add_argument("--precio2", choices=["mayorista", "credito", "ninguno"], default="mayorista",
                    help="A donde va la lista 'Precio dos' (RGN2) de SISCOM")
    ap.add_argument("--stock-negativo", choices=["cero", "error"], default="cero",
                    help="Que hacer con existencias negativas (default: pasarlas a 0)")
    ap.add_argument("--productos", choices=["todos", "activos"], default="todos",
                    help="Importar todos los articulos o solo los activos")
    ap.add_argument("--incluir-propietarios", action="store_true",
                    help="Incluir como clientes a las personas/empresas emisoras (RUC propios)")
    ap.add_argument("--reporte", default="", help="Ruta del reporte JSON (opcional)")
    return ap.parse_args()


def cargar_plan(origen, args):
    if not os.path.isfile(origen):
        raise SystemExit(f"No existe el archivo origen: {origen}")
    con = sqlite3.connect(f"file:{origen.replace(os.sep, '/')}?mode=ro", uri=True)
    # Filas como dict para poder usar r.get(...) sin fallar con columnas opcionales.
    con.row_factory = lambda cursor, fila: {
        col[0]: fila[idx] for idx, col in enumerate(cursor.description)
    }
    cur = con.cursor()

    # ---------------- Personas ----------------
    personas = {}
    for r in cur.execute("""SELECT IdPersona, NumeroIdentificacion, Nombres, Apellidos, Direccion,
                                   Telefono1, Telefono2, EMail, IDTipoIdentificacion, EstadoRegistro
                            FROM Persona"""):
        personas[int(r["IdPersona"])] = dict(r)

    # ---------------- Categorias ----------------
    cat_nombre_por_id = {}
    cat_canonica = {}
    for r in cur.execute("SELECT IDCategoriaArticulo, Nombre FROM CategoriaArticulo"):
        nombre = limpiar(r["Nombre"], 100)
        if not nombre:
            continue
        clave = norm(nombre)
        if clave not in cat_canonica:
            cat_canonica[clave] = nombre
        cat_nombre_por_id[int(r["IDCategoriaArticulo"])] = clave

    # ---------------- Proveedores ----------------
    proveedores = []
    proveedor_ids_validos = set()
    proveedores_omitidos = []
    for r in cur.execute("""SELECT IDProveedor, IDPersona, DiasPlazoCredito, EstadoRegistro
                            FROM Proveedor ORDER BY IDProveedor"""):
        pid = int(r["IDPersona"] or 0)
        p = personas.get(pid)
        if not p:
            proveedores_omitidos.append({"id": r["IDProveedor"], "motivo": "persona inexistente"})
            continue
        nombre = nombre_persona(p) or f"Proveedor {r['IDProveedor']}"
        proveedores.append({
            "legacy_id": int(r["IDProveedor"]),
            "name": limpiar(nombre, 150),
            "ruc": limpiar(p.get("NumeroIdentificacion"), 20) or None,
            "phone": limpiar_telefono(p.get("Telefono1") or p.get("Telefono2")),
            "email": limpiar_email(p.get("EMail")),
            "address": limpiar(p.get("Direccion"), 200) or None,
            "credit_term_days": plazo_enum(r.get("DiasPlazoCredito")),
        })
        proveedor_ids_validos.add(int(r["IDProveedor"]))

    # ---------------- Vendedores ----------------
    vendedores = []
    for r in cur.execute("""SELECT v.IDVendedor, v.PorcentajeComision, v.EstadoRegistro,
                                   e.IDPersona
                            FROM Vendedor v
                            LEFT JOIN Empleado e ON e.IDEmpleado = v.IDEmpleado
                            ORDER BY v.IDVendedor"""):
        p = personas.get(int(r["IDPersona"] or 0)) or {}
        nombre = nombre_persona(p) or f"Vendedor {r['IDVendedor']}"
        vendedores.append({
            "legacy_id": int(r["IDVendedor"]),
            "name": limpiar(nombre, 150),
            "phone": limpiar_telefono(p.get("Telefono1")),
            "commission_percent": dec2(r.get("PorcentajeComision") or 0),
            "active": (r.get("EstadoRegistro") or "A") == "A",
        })

    # ---------------- Clientes ----------------
    ventas_por_eventual = {}
    for r in cur.execute("""SELECT IDClienteEventual, COUNT(*) n FROM Venta
                            WHERE IDClienteEventual IS NOT NULL GROUP BY IDClienteEventual"""):
        ventas_por_eventual[int(r["IDClienteEventual"])] = int(r["n"])

    clientes = []
    vistos_ced = set()
    vistos_nombre = set()
    clientes_stats = {"formales": 0, "eventuales": 0, "eventuales_omitidos": 0,
                      "duplicados": 0, "propietarios_omitidos": 0, "generico": 0}

    # Cliente generico Consumidor Final (igual convencion que usa la Caja de NovaSysT)
    clientes.append({
        "full_name": "Consumidor Final", "cedula": "9999999998", "business_name": None,
        "phone": None, "email": None, "address": None, "customer_type": "efectivo",
        "price_list": "contado", "credit_limit": 0.0, "credit_term_days": "0", "active": True,
        "origen": "generico",
    })
    vistos_ced.add("9999999998")
    vistos_nombre.add(norm("Consumidor Final"))
    clientes_stats["generico"] = 1

    def agregar_cliente(p, cedula, tipo, credito, cupo, plazo, activo, origen, nombre_extra=""):
        nombre = limpiar(nombre_extra or nombre_persona(p), 150)
        if not nombre:
            return False
        nombre_n = norm(nombre)
        if nombre_n in ("consumidor final", "venta de mostrador"):
            clientes_stats["generico"] += 1
            return False
        ced = limpiar(cedula, 20) or None
        if ced in PLACEHOLDER_IDS:
            clientes_stats["generico"] += 1
            return False
        if ced and ced in RUC_PROPIOS and not args.incluir_propietarios:
            clientes_stats["propietarios_omitidos"] += 1
            return False
        if (ced and ced in vistos_ced) or (nombre_n in vistos_nombre):
            clientes_stats["duplicados"] += 1
            return False
        clientes.append({
            "full_name": nombre, "cedula": ced, "business_name": None,
            "phone": limpiar_telefono(p.get("Telefono1") or p.get("Telefono2")),
            "email": limpiar_email(p.get("EMail")),
            "address": limpiar(p.get("Direccion"), 200) or None,
            "customer_type": tipo, "price_list": "contado",
            "credit_limit": dec2(cupo or 0), "credit_term_days": plazo_enum(plazo),
            "active": bool(activo), "origen": origen,
        })
        if ced:
            vistos_ced.add(ced)
        vistos_nombre.add(nombre_n)
        return True

    # Clientes formales
    for r in cur.execute("""SELECT c.IDCliente, c.Codigo, c.IDPersona, c.EstadoRegistro,
                                   c.DiasPlazoCredito, c.ValorCupoCredito, c.IDTipoFormaPago
                            FROM Cliente c ORDER BY c.IDCliente"""):
        p = personas.get(int(r["IDPersona"] or 0)) or {}
        tipo = "credito" if int(r["IDTipoFormaPago"] or 0) == 2 else "efectivo"
        nombre = nombre_persona(p) or f"Cliente {r['Codigo'] or r['IDCliente']}"
        if agregar_cliente(p, p.get("NumeroIdentificacion"), tipo, True,
                           r.get("ValorCupoCredito"), r.get("DiasPlazoCredito"),
                           (r.get("EstadoRegistro") or "A") == "A", "formal", nombre):
            clientes_stats["formales"] += 1

    # Clientes eventuales
    if args.clientes_eventuales != "ninguno":
        for r in cur.execute("""SELECT ce.IDClienteEventual, ce.IDPersona, ce.EstadoRegistro
                                FROM ClienteEventual ce ORDER BY ce.IDClienteEventual"""):
            ce_id = int(r["IDClienteEventual"])
            p = personas.get(int(r["IDPersona"] or 0))
            if not p:
                clientes_stats["eventuales_omitidos"] += 1
                continue
            ident = limpiar(p.get("NumeroIdentificacion"), 20)
            ventas_n = ventas_por_eventual.get(ce_id, 0)
            incluir = True
            if args.clientes_eventuales == "recurrentes":
                incluir = (ventas_n >= max(1, args.min_ventas_evento)) or (len(ident) == 13)
            if not incluir:
                clientes_stats["eventuales_omitidos"] += 1
                continue
            if agregar_cliente(p, ident, "efectivo", False, 0, 0,
                               (r.get("EstadoRegistro") or "A") == "A", "eventual"):
                clientes_stats["eventuales"] += 1
            else:
                clientes_stats["eventuales_omitidos"] += 1

    # ---------------- Articulos, stock y precios ----------------
    stock = defaultdict(dict)
    for r in cur.execute("""SELECT IDArticulo, IDBodega, CantidadExistencia, CostoContable,
                                   PuntoReorden, CapacidadMaxima
                            FROM ArticuloBodega"""):
        stock[int(r["IDArticulo"])][int(r["IDBodega"])] = {
            "qty": float(r["CantidadExistencia"] or 0),
            "costo": float(r["CostoContable"] or 0),
            "reorden": int(r["PuntoReorden"] or 0),
            "max": int(r["CapacidadMaxima"] or 0),
        }

    precios = {}
    for r in cur.execute("""SELECT IDArticulo, IDDetallePrecio, Valor
                            FROM ArticuloPrecios WHERE IDDetallePrecio IN (1, 2)"""):
        precios[(int(r["IDArticulo"]), int(r["IDDetallePrecio"]))] = float(r["Valor"] or 0)

    ultimo_prov = {}
    for r in cur.execute("""SELECT dc.IDArticulo, c.IDProveedor
                            FROM DetalleCompra dc JOIN Compra c ON c.IDCompra = dc.IDCompra
                            ORDER BY c.Fecha ASC"""):
        ultimo_prov[int(r["IDArticulo"])] = int(r["IDProveedor"] or 0)

    productos = []
    categorias_usadas = set()
    stats_prod = {
        "total_origen": 0, "activos_origen": 0, "incluidos": 0, "activos_incluidos": 0,
        "omitidos_inactivos": 0, "negativos_filas": 0, "negativos_unidades": 0.0,
        "sin_precio1": 0, "sin_precio2": 0, "sin_costo": 0,
        "stock_local_bruto": 0.0, "stock_local_importado": 0.0, "stock_matriz_importado": 0.0,
        "valor_inventario": 0.0, "suma_precio_contado": 0.0,
    }
    tiene_negativos = False

    for r in cur.execute("""SELECT IDArticulo, Codigo, Nombre, IDCategoria, IDProveedor,
                                   CodigoBarra, EstadoRegistro, PrecioVentaPublico
                            FROM Articulo ORDER BY IDArticulo"""):
        aid = int(r["IDArticulo"])
        activo = (r.get("EstadoRegistro") or "A") == "A"
        stats_prod["total_origen"] += 1
        if activo:
            stats_prod["activos_origen"] += 1
        if args.productos == "activos" and not activo:
            stats_prod["omitidos_inactivos"] += 1
            continue

        st = stock.get(aid, {})
        st1 = st.get(1, {"qty": 0.0, "costo": 0.0, "reorden": 0, "max": 0})
        st2 = st.get(2, {"qty": 0.0, "costo": 0.0, "reorden": 0, "max": 0})
        qty1 = st1["qty"]
        qty2 = st2["qty"]
        if qty1 < 0 or qty2 < 0:
            tiene_negativos = True
        if qty1 < 0:
            stats_prod["negativos_filas"] += 1
            stats_prod["negativos_unidades"] += qty1
        if qty2 < 0:
            stats_prod["negativos_filas"] += 1
            stats_prod["negativos_unidades"] += qty2
        qty1_imp = max(0, int(round(qty1)))
        qty2_imp = max(0, int(round(qty2)))
        if args.stock_negativo == "error" and (qty1 < 0 or qty2 < 0):
            continue

        costo = st1.get("costo") or 0
        if costo <= 0:
            costo = st2.get("costo") or 0
        costo = max(0.0, dec2(costo))
        if costo <= 0:
            stats_prod["sin_costo"] += 1

        p1 = precios.get((aid, 1), 0.0)
        p2 = precios.get((aid, 2), 0.0)
        if p1 <= 0:
            p1 = float(r["PrecioVentaPublico"] or 0)
        if p1 <= 0:
            stats_prod["sin_precio1"] += 1
        if p2 <= 0:
            stats_prod["sin_precio2"] += 1
        sale_price = max(0.0, dec2(p1))
        if args.precio2 == "mayorista":
            price_credito = sale_price
            price_mayorista = max(0.0, dec2(p2)) if p2 > 0 else 0.0
        elif args.precio2 == "credito":
            price_credito = max(0.0, dec2(p2)) if p2 > 0 else sale_price
            price_mayorista = 0.0
        else:
            price_credito = sale_price
            price_mayorista = 0.0

        codigo = limpiar(r.get("Codigo"), 50)
        sku = codigo or f"SIS-{aid}"
        barcode = limpiar(r.get("CodigoBarra"), 60) or None
        nombre = limpiar(r.get("Nombre"), 150) or f"ARTICULO {sku}"
        clave_cat = cat_nombre_por_id.get(int(r["IDCategoria"] or 0))
        if clave_cat:
            categorias_usadas.add(clave_cat)

        prov_id = int(r["IDProveedor"] or 0)
        if prov_id not in proveedor_ids_validos:
            prov_id = ultimo_prov.get(aid, 0)
        if prov_id not in proveedor_ids_validos:
            prov_id = 0

        min_stock = max(int(st1.get("reorden") or 0), int(st2.get("reorden") or 0))
        max_stock = max(int(st1.get("max") or 0), int(st2.get("max") or 0))

        productos.append({
            "legacy_id": aid, "sku": sku, "barcode": barcode, "name": nombre,
            "category_norm": clave_cat, "supplier_legacy": prov_id or None,
            "unit_measure": "unidad", "presentacion": None,
            "cost_price": costo, "sale_price": sale_price,
            "price_credito": price_credito, "price_mayorista": price_mayorista,
            "min_stock": min_stock, "max_stock": max_stock,
            "current_stock": qty1_imp, "stock_matriz": qty2_imp,
            "active": activo,
        })
        stats_prod["incluidos"] += 1
        if activo:
            stats_prod["activos_incluidos"] += 1
        stats_prod["stock_local_bruto"] += qty1 + qty2 * 0  # solo referencia local
        stats_prod["stock_local_importado"] += qty1_imp
        stats_prod["stock_matriz_importado"] += qty2_imp
        stats_prod["valor_inventario"] += (qty1_imp + qty2_imp) * costo
        stats_prod["suma_precio_contado"] += sale_price

    if args.stock_negativo == "error" and tiene_negativos:
        raise SystemExit(
            f"Hay existencias negativas en SISCOM ({stats_prod['negativos_filas']} filas, "
            f"{stats_prod['negativos_unidades']:.0f} unidades). Use --stock-negativo cero o depure primero."
        )

    categorias = [cat_canonica[k] for k in sorted(categorias_usadas)]
    resumen = {
        "productos_origen": stats_prod["total_origen"],
        "productos_activos_origen": stats_prod["activos_origen"],
        "productos_incluidos": stats_prod["incluidos"],
        "productos_activos_incluidos": stats_prod["activos_incluidos"],
        "productos_inactivos_omitidos": stats_prod["omitidos_inactivos"],
        "categorias_unicas_usadas": len(categorias),
        "proveedores_incluidos": len(proveedores),
        "proveedores_omitidos": proveedores_omitidos,
        "vendedores_incluidos": len(vendedores),
        "vendedores_activos": sum(1 for v in vendedores if v["active"]),
        "clientes_incluidos": len(clientes),
        "clientes_detalle": clientes_stats,
        "stock_negativo_filas": stats_prod["negativos_filas"],
        "stock_negativo_unidades": round(stats_prod["negativos_unidades"], 2),
        "stock_local_importado": stats_prod["stock_local_importado"],
        "stock_matriz_importado": stats_prod["stock_matriz_importado"],
        "stock_total_importado": stats_prod["stock_local_importado"] + stats_prod["stock_matriz_importado"],
        "productos_sin_costo": stats_prod["sin_costo"],
        "productos_sin_precio1": stats_prod["sin_precio1"],
        "productos_sin_precio2": stats_prod["sin_precio2"],
        "valor_inventario_costo": round(stats_prod["valor_inventario"], 2),
        "suma_precio_contado": round(stats_prod["suma_precio_contado"], 2),
    }
    con.close()
    return {
        "categorias": categorias,
        "categorias_por_clave": {norm(c): c for c in categorias},
        "proveedores": proveedores,
        "vendedores": vendedores,
        "clientes": clientes,
        "productos": productos,
        "resumen": resumen,
    }


def aplicar_plan(plan, args):
    raiz = str(Path(__file__).resolve().parent.parent)
    if raiz not in sys.path:
        sys.path.insert(0, raiz)
    from app import create_app
    from app.extensions import db
    from app import models

    app = create_app()
    with app.app_context():
        db.create_all()
        res = {"categorias_creadas": 0, "categorias_existentes": 0,
               "proveedores_creados": 0, "proveedores_actualizados": 0,
               "vendedores_creados": 0, "vendedores_actualizados": 0,
               "clientes_creados": 0, "clientes_actualizados": 0,
               "productos_creados": 0, "productos_actualizados": 0}

        # --- Categorias (insercion en bloque) ---
        cat_existentes = {norm(c.name): c for c in models.Category.query.all()}
        nuevas_cat = []
        for nombre in plan["categorias"]:
            clave = norm(nombre)
            if clave in cat_existentes:
                res["categorias_existentes"] += 1
            else:
                nuevas_cat.append({"name": nombre[:100]})
                cat_existentes[clave] = True
                res["categorias_creadas"] += 1
        if nuevas_cat:
            db.session.execute(models.Category.__table__.insert(), nuevas_cat)
            db.session.commit()
            print(f"  Categorias insertadas: {len(nuevas_cat)}", flush=True)
        cat_id_por_clave = {norm(c.name): c.category_id for c in models.Category.query.all()}

        # --- Proveedores ---
        prov_ex = models.Supplier.query.all()
        prov_por_ruc = {norm(s.ruc): s for s in prov_ex if s.ruc}
        prov_por_nombre = {norm(s.name): s for s in prov_ex}
        nuevos_prov = []
        for d in plan["proveedores"]:
            s = prov_por_ruc.get(norm(d["ruc"])) if d["ruc"] else None
            if not s:
                s = prov_por_nombre.get(norm(d["name"]))
            if s:
                s.name = d["name"]; s.ruc = d["ruc"] or s.ruc; s.phone = d["phone"] or s.phone
                s.email = d["email"] or s.email; s.address = d["address"] or s.address
                s.credit_term_days = d["credit_term_days"]
                res["proveedores_actualizados"] += 1
            else:
                nuevos_prov.append({
                    "name": d["name"], "ruc": d["ruc"], "phone": d["phone"],
                    "email": d["email"], "address": d["address"],
                    "credit_term_days": d["credit_term_days"],
                })
                res["proveedores_creados"] += 1
        if nuevos_prov:
            db.session.execute(models.Supplier.__table__.insert(), nuevos_prov)
        db.session.commit()
        prov_por_ruc = {}
        prov_por_nombre = {}
        for s in models.Supplier.query.all():
            if s.ruc:
                prov_por_ruc[norm(s.ruc)] = s
            prov_por_nombre.setdefault(norm(s.name), s)
        prov_id_por_legacy = {}
        for d in plan["proveedores"]:
            s = prov_por_ruc.get(norm(d["ruc"])) if d["ruc"] else None
            if not s:
                s = prov_por_nombre.get(norm(d["name"]))
            if s:
                prov_id_por_legacy[d["legacy_id"]] = s.supplier_id

        # --- Vendedores ---
        vend_existentes = {norm(v.name): v for v in models.Seller.query.all()}
        nuevos_vend = []
        for d in plan["vendedores"]:
            v = vend_existentes.get(norm(d["name"]))
            if v:
                v.phone = d["phone"] or v.phone
                v.commission_percent = d["commission_percent"]
                v.active = d["active"]
                res["vendedores_actualizados"] += 1
            else:
                nuevos_vend.append({
                    "name": d["name"], "phone": d["phone"],
                    "commission_percent": d["commission_percent"], "active": d["active"],
                })
                res["vendedores_creados"] += 1
        if nuevos_vend:
            db.session.execute(models.Seller.__table__.insert(), nuevos_vend)
        db.session.commit()

        # --- Clientes (insercion en bloque por lotes) ---
        cli_ex = models.Customer.query.all()
        cli_por_ced = {norm(c.cedula): c for c in cli_ex if c.cedula}
        cli_por_nombre = {}
        for c in cli_ex:
            cli_por_nombre.setdefault(norm(c.full_name), c)
        nuevos_cli = []
        for d in plan["clientes"]:
            c = cli_por_ced.get(norm(d["cedula"])) if d["cedula"] else None
            if not c:
                c = cli_por_nombre.get(norm(d["full_name"]))
            if c:
                c.full_name = d["full_name"]
                if d["cedula"]:
                    c.cedula = d["cedula"]
                c.phone = d["phone"] or c.phone
                c.email = d["email"] or c.email
                c.address = d["address"] or c.address
                c.customer_type = d["customer_type"]
                c.price_list = d["price_list"]
                c.credit_limit = d["credit_limit"]
                c.credit_term_days = d["credit_term_days"]
                c.active = d["active"]
                res["clientes_actualizados"] += 1
            else:
                nuevos_cli.append({
                    "full_name": d["full_name"], "cedula": d["cedula"], "phone": d["phone"],
                    "email": d["email"], "address": d["address"], "customer_type": d["customer_type"],
                    "price_list": d["price_list"], "credit_limit": d["credit_limit"],
                    "credit_term_days": d["credit_term_days"], "active": d["active"], "points": 0,
                })
                res["clientes_creados"] += 1
        db.session.commit()
        total_cli = len(nuevos_cli)
        for i in range(0, total_cli, 500):
            db.session.execute(models.Customer.__table__.insert(), nuevos_cli[i:i + 500])
            db.session.commit()
            print(f"  Clientes insertados: {min(i + 500, total_cli)}/{total_cli}", flush=True)

        # --- Productos (insercion en bloque por lotes de 1000) ---
        prod_existentes = {}
        for p in models.Product.query.all():
            if p.sku:
                prod_existentes[norm(p.sku)] = p
        nuevos_prod = []
        actualizados_prod = []
        for d in plan["productos"]:
            p = prod_existentes.get(norm(d["sku"]))
            cat_id = cat_id_por_clave.get(d["category_norm"]) if d["category_norm"] else None
            sup_id = prov_id_por_legacy.get(d["supplier_legacy"]) if d["supplier_legacy"] else None
            if p:
                p.barcode = d["barcode"] or p.barcode
                p.name = d["name"]
                p.category_id = cat_id
                p.supplier_id = sup_id
                p.cost_price = d["cost_price"]
                p.sale_price = d["sale_price"]
                p.price_credito = d["price_credito"]
                p.price_mayorista = d["price_mayorista"]
                p.min_stock = d["min_stock"]
                p.max_stock = d["max_stock"]
                p.current_stock = d["current_stock"]
                p.stock_matriz = d["stock_matriz"]
                p.active = d["active"]
                actualizados_prod.append(p)
                res["productos_actualizados"] += 1
            else:
                nuevos_prod.append({
                    "sku": d["sku"], "barcode": d["barcode"], "name": d["name"],
                    "category_id": cat_id, "supplier_id": sup_id,
                    "unit_measure": d["unit_measure"], "presentacion": d["presentacion"],
                    "cost_price": d["cost_price"], "sale_price": d["sale_price"],
                    "price_credito": d["price_credito"], "price_mayorista": d["price_mayorista"],
                    "min_stock": d["min_stock"], "max_stock": d["max_stock"],
                    "current_stock": d["current_stock"], "stock_matriz": d["stock_matriz"],
                    "active": d["active"],
                })
                res["productos_creados"] += 1
        if actualizados_prod:
            db.session.commit()
        total_prod = len(nuevos_prod)
        for i in range(0, total_prod, 1000):
            db.session.execute(models.Product.__table__.insert(), nuevos_prod[i:i + 1000])
            db.session.commit()
            print(f"  Productos insertados: {min(i + 1000, total_prod)}/{total_prod}", flush=True)

        # --- Validacion contra el plan (consulta ligera de columnas) ---
        from sqlalchemy import select
        filas = db.session.execute(select(
            models.Product.sku, models.Product.current_stock, models.Product.stock_matriz,
            models.Product.cost_price, models.Product.sale_price, models.Product.price_mayorista,
            models.Product.active,
        )).all()
        por_sku = {norm(r[0]): r for r in filas if r[0]}
        faltantes = 0
        stock_local_t = 0
        stock_matriz_t = 0
        valor_t = 0.0
        activos_t = 0
        for d in plan["productos"]:
            r = por_sku.get(norm(d["sku"]))
            if not r:
                faltantes += 1
                continue
            stock_local_t += int(r[1] or 0)
            stock_matriz_t += int(r[2] or 0)
            valor_t += (int(r[1] or 0) + int(r[2] or 0)) * float(r[3] or 0)
            if r[6]:
                activos_t += 1
        muestra = []
        for d in plan["productos"][:5]:
            r = por_sku.get(norm(d["sku"]))
            if r:
                muestra.append({
                    "sku": r[0], "name": d["name"], "sale_price": float(r[4] or 0),
                    "price_mayorista": float(r[5] or 0), "cost_price": float(r[3] or 0),
                    "local": r[1], "matriz": r[2],
                })
        esperado = plan["resumen"]
        validacion = {
            "faltantes": faltantes,
            "productos_ok": faltantes == 0,
            "stock_total_ok": abs((stock_local_t + stock_matriz_t) - esperado["stock_total_importado"]) < 0.01,
            "stock_local_ok": stock_local_t == esperado["stock_local_importado"],
            "stock_matriz_ok": stock_matriz_t == esperado["stock_matriz_importado"],
            "activos_ok": activos_t == esperado["productos_activos_incluidos"],
            "valor_inventario_ok": abs(valor_t - esperado["valor_inventario_costo"]) < 0.05,
            "stock_local_target": stock_local_t,
            "stock_matriz_target": stock_matriz_t,
            "valor_inventario_target": round(valor_t, 2),
            "activos_target": activos_t,
            "muestra_productos": muestra,
        }
        validacion["ok"] = all(validacion[k] for k in (
            "productos_ok", "stock_total_ok", "stock_local_ok", "stock_matriz_ok",
            "activos_ok", "valor_inventario_ok"))
        return res, validacion


def _url_segura(url):
    """Devuelve la URL destino sin usuario ni contraseña, para reportes."""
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
        # En simulacion no debe tocar ninguna base destino.
        destino_url = ""

    log("Leyendo origen SISCOM (solo lectura)...")
    t0 = datetime.now()
    plan = cargar_plan(args.origen, args)
    log(f"Origen leido en {(datetime.now() - t0).total_seconds():.1f}s")

    reporte = {
        "generado": datetime.now().isoformat(timespec="seconds"),
        "modo": "aplicado" if args.aplicar else "simulacion",
        "origen": args.origen,
        "destino": _url_segura(destino_url) if destino_url else "(ninguno: simulacion)",
        "opciones": {
            "clientes_eventuales": args.clientes_eventuales,
            "min_ventas_evento": args.min_ventas_evento,
            "precio2": args.precio2,
            "stock_negativo": args.stock_negativo,
            "productos": args.productos,
            "incluir_propietarios": args.incluir_propietarios,
        },
        "resumen": plan["resumen"],
    }

    if args.aplicar:
        log("Aplicando importacion en la base destino...")
        t1 = datetime.now()
        cambios, validacion = aplicar_plan(plan, args)
        log(f"Importacion aplicada en {(datetime.now() - t1).total_seconds():.1f}s")
        reporte["cambios"] = cambios
        reporte["validacion"] = validacion
    else:
        reporte["validacion"] = None

    r = plan["resumen"]
    log("")
    log("=== RESUMEN IMPORTACION SISCOM -> NOVASYST (FASE 1) ===")
    log(f"Modo: {reporte['modo']}")
    log(f"Productos: {r['productos_incluidos']} incluidos de {r['productos_origen']} "
        f"({r['productos_activos_incluidos']} activos, {r['productos_inactivos_omitidos']} inactivos omitidos)")
    log(f"Categorias unicas usadas: {r['categorias_unicas_usadas']}")
    log(f"Proveedores: {r['proveedores_incluidos']} (omitidos: {len(r['proveedores_omitidos'])})")
    log(f"Vendedores: {r['vendedores_incluidos']} ({r['vendedores_activos']} activos)")
    log(f"Clientes: {r['clientes_incluidos']} -> {r['clientes_detalle']}")
    log(f"Stock local importado: {r['stock_local_importado']} | Stock matriz: {r['stock_matriz_importado']} | "
        f"Total: {r['stock_total_importado']}")
    log(f"Stock negativo en origen: {r['stock_negativo_filas']} filas / {r['stock_negativo_unidades']} unidades "
        f"(opcion: {args.stock_negativo})")
    log(f"Productos sin costo: {r['productos_sin_costo']} | sin precio contado: {r['productos_sin_precio1']} | "
        f"sin precio 2: {r['productos_sin_precio2']}")
    log(f"Valor inventario a costo: ${r['valor_inventario_costo']:,.2f}")
    if args.aplicar:
        c = reporte["cambios"]
        v = reporte["validacion"]
        log("")
        log("=== CAMBIOS APLICADOS ===")
        log(f"Categorias: {c['categorias_creadas']} creadas, {c['categorias_existentes']} existentes")
        log(f"Proveedores: {c['proveedores_creados']} creados, {c['proveedores_actualizados']} actualizados")
        log(f"Vendedores: {c['vendedores_creados']} creados, {c['vendedores_actualizados']} actualizados")
        log(f"Clientes: {c['clientes_creados']} creados, {c['clientes_actualizados']} actualizados")
        log(f"Productos: {c['productos_creados']} creados, {c['productos_actualizados']} actualizados")
        log(f"Validacion: {'OK' if v['ok'] else 'CON DIFERENCIAS'} | stock local {v['stock_local_target']} | "
            f"matriz {v['stock_matriz_target']} | activos {v['activos_target']} | "
            f"valor ${v['valor_inventario_target']:,.2f}")
        if not v["ok"]:
            log(f"  Faltantes: {v['faltantes']} | detalle validacion: {v}")
    else:
        log("")
        log("MODO SIMULACION: no se escribio nada. Agregue --aplicar y --database-url para cargar en una base local.")

    ruta_reporte = args.reporte or os.path.join(
        tempfile.gettempdir(), f"reporte_importacion_siscom_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
    Path(ruta_reporte).parent.mkdir(parents=True, exist_ok=True)
    with open(ruta_reporte, "w", encoding="utf-8") as f:
        json.dump(reporte, f, ensure_ascii=False, indent=2)
    log(f"Reporte guardado en: {ruta_reporte}")

    if args.aplicar and not reporte["validacion"]["ok"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()

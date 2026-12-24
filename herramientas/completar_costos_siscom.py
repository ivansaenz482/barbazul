#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Completa el costo (cost_price) de productos de NovaSysT que quedaron en 0,
buscando el último costo real de compra (> 0) en DetalleCompra de SISCOM.

No usa Articulo.CostoContable porque en SISCOM suele venir con el valor por
defecto 15 aunque el costo real de bodega sea 0.

Solo actualiza productos cuyo cost_price actual sea NULL o <= 0.
Por defecto solo simula. Uso:
  python herramientas/completar_costos_siscom.py
  python herramientas/completar_costos_siscom.py --aplicar --database-url sqlite:///C:/ruta/local.db
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
import unicodedata
from datetime import datetime
from pathlib import Path

ORIGEN_POR_DEFECTO = r"D:\MIGRACION_NOVASYST_20261222\03_datos\datos_extraidos.sqlite"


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


def entero(valor):
    try:
        if valor in (None, ""):
            return None
        return int(float(valor))
    except (ValueError, TypeError):
        return None


def monto(valor):
    try:
        return round(float(valor or 0), 4)
    except (ValueError, TypeError):
        return 0.0


def parsear_args():
    ap = argparse.ArgumentParser(description="Completar costos faltantes desde SISCOM")
    ap.add_argument("--origen", default=ORIGEN_POR_DEFECTO)
    ap.add_argument("--aplicar", action="store_true")
    ap.add_argument("--database-url", default="")
    ap.add_argument("--permitir-produccion", action="store_true")
    ap.add_argument("--reporte", default="")
    return ap.parse_args()


def cargar_plan(origen):
    if not os.path.isfile(origen):
        raise SystemExit(f"No existe el archivo origen: {origen}")
    con = sqlite3.connect(f"file:{origen.replace(os.sep, '/')}?mode=ro", uri=True)
    con.row_factory = lambda cursor, fila: {col[0]: fila[idx] for idx, col in enumerate(cursor.description)}
    cur = con.cursor()

    costos = {}
    sku_por_legacy = {}
    for r in cur.execute("SELECT IDArticulo, Codigo, CostoContable FROM Articulo ORDER BY IDArticulo"):
        sku = norm(limpiar(r.get("Codigo"), 50))
        if not sku:
            continue
        aid = entero(r.get("IDArticulo"))
        costos[sku] = {
            "legacy_id": aid,
            "sku": limpiar(r.get("Codigo"), 50),
            "costo_contable": monto(r.get("CostoContable")),
            "ultima_compra": 0.0,
        }
        if aid is not None:
            sku_por_legacy[aid] = sku

    # Último costo real de compra por artículo (solo el más reciente con costo > 0)
    vistos = set()
    for r in cur.execute("""
        SELECT dc.IDArticulo, dc.CostoUnitario
        FROM DetalleCompra dc
        JOIN Compra c ON c.IDCompra = dc.IDCompra
        WHERE COALESCE(dc.CostoUnitario, 0) > 0
        ORDER BY c.Fecha DESC, c.IDCompra DESC
    """):
        aid = entero(r.get("IDArticulo"))
        if aid is None or aid in vistos:
            continue
        vistos.add(aid)
        sku = sku_por_legacy.get(aid)
        if sku:
            costos[sku]["ultima_compra"] = monto(r.get("CostoUnitario"))
    con.close()

    # elegir costo sugerido por SKU normalizado (solo costos reales de compra;
    # Articulo.CostoContable de SISCOM suele ser un valor por defecto 15 poco fiable)
    sugeridos = {}
    for sku_n, d in costos.items():
        costo_red = round(d["ultima_compra"], 2)
        if costo_red > 0:
            sugeridos[sku_n] = {
                "sku": d["sku"],
                "legacy_id": d["legacy_id"],
                "costo_sugerido": costo_red,
                "origen": "ultima_compra",
            }

    return {
        "sugeridos": sugeridos,
        "resumen": {
            "articulos_origen": len(costos),
            "articulos_con_costo_candidato": len(sugeridos),
        },
    }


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
    from sqlalchemy import text
    from app import create_app
    from app.extensions import db
    from app import models

    app = create_app()
    with app.app_context():
        db.create_all()
        productos = db.session.query(
            models.Product.product_id, models.Product.sku, models.Product.name,
            models.Product.cost_price,
        ).filter(models.Product.cost_price.is_(None) | (models.Product.cost_price <= 0)).all()
        cambios = []
        sin_valor = []
        for pid, sku, nombre, costo_actual in productos:
            sug = plan["sugeridos"].get(norm(sku))
            if not sug:
                sin_valor.append({"product_id": pid, "sku": sku, "nombre": nombre})
                continue
            cambios.append({
                "product_id": pid, "sku": sku, "nombre": nombre,
                "costo_anterior": float(costo_actual or 0), "costo_nuevo": sug["costo_sugerido"],
                "origen": sug["origen"],
            })
        log(f"  Productos con costo <= 0 en destino: {len(productos)} | con costo sugerido: {len(cambios)} | sin valor: {len(sin_valor)}")
        for i in range(0, len(cambios), 200):
            chunk = cambios[i:i + 200]
            casos, params, ids = [], {}, []
            for j, c in enumerate(chunk):
                casos.append(f"WHEN :pid{j} THEN :costo{j}")
                params[f"pid{j}"] = int(c["product_id"])
                params[f"costo{j}"] = c["costo_nuevo"]
                ids.append(str(int(c["product_id"])))
            sql = (f"UPDATE products SET cost_price = CASE product_id {' '.join(casos)} END "
                   f"WHERE product_id IN ({','.join(ids)}) AND (cost_price IS NULL OR cost_price <= 0)")
            db.session.execute(text(sql), params)
            db.session.commit()
            log(f"  Productos actualizados: {min(i + 200, len(cambios))}/{len(cambios)}")

        # Validación
        restantes = db.session.query(db.func.count(models.Product.product_id)).filter(
            models.Product.cost_price.is_(None) | (models.Product.cost_price <= 0)).scalar() or 0
        actualizados_ok = 0
        ids_cambiados = [int(c["product_id"]) for c in cambios]
        if ids_cambiados:
            for i in range(0, len(ids_cambiados), 500):
                chunk_ids = ids_cambiados[i:i + 500]
                actualizados_ok += db.session.query(db.func.count(models.Product.product_id)).filter(
                    models.Product.product_id.in_(chunk_ids), models.Product.cost_price > 0).scalar() or 0
        validacion = {
            "ok": actualizados_ok == len(cambios),
            "productos_con_costo_cero_antes": len(productos),
            "productos_actualizados": len(cambios),
            "productos_actualizados_verificados": actualizados_ok,
            "productos_sin_costo_sugerido": len(sin_valor),
            "restantes_costo_cero": int(restantes),
            "muestra_sin_valor": sin_valor[:10],
        }
        return {"productos_actualizados": len(cambios), "muestra_cambios": cambios[:15]}, validacion


def main():
    args = parsear_args()
    destino_url = args.database_url or os.environ.get("DATABASE_URL", "")
    if args.aplicar:
        if not destino_url:
            raise SystemExit("Para --aplicar indique --database-url o la variable DATABASE_URL.")
        es_sqlite = destino_url.lower().startswith("sqlite")
        if not es_sqlite and not args.permitir_produccion:
            raise SystemExit("Destino no SQLite bloqueado. Use una base local o --permitir-produccion.")
        os.environ["DATABASE_URL"] = destino_url
    else:
        destino_url = ""

    t0 = datetime.now()
    log("Leyendo costos de SISCOM (solo lectura)...")
    plan = cargar_plan(args.origen)
    log(f"Origen leido en {(datetime.now() - t0).total_seconds():.1f}s")
    reporte = {
        "generado": datetime.now().isoformat(timespec="seconds"),
        "modo": "aplicado" if args.aplicar else "simulacion",
        "origen": args.origen,
        "destino": _url_segura(destino_url) if destino_url else "(ninguno: simulacion)",
        "resumen": plan["resumen"],
    }
    if args.aplicar:
        cambios, validacion = aplicar_plan(plan, args)
        reporte["cambios"] = cambios
        reporte["validacion"] = validacion

        log("")
        log("=== COMPLETAR COSTOS SISCOM -> NOVASYST ===")
        log(f"Modo: {reporte['modo']}")
        log(f"Productos actualizados: {cambios['productos_actualizados']}")
        log(f"Validacion: {'OK' if validacion['ok'] else 'CON DIFERENCIAS'} | restantes con costo 0: {validacion['restantes_costo_cero']}")
        if not validacion["ok"]:
            log(f"Detalle: {validacion}")
    else:
        log("MODO SIMULACION: no se escribio nada.")

    ruta = args.reporte or os.path.join(
        tempfile.gettempdir(), f"reporte_costos_siscom_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
    Path(ruta).parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(reporte, f, ensure_ascii=False, indent=2)
    log(f"Reporte guardado en: {ruta}")
    if args.aplicar and not reporte["validacion"]["ok"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()

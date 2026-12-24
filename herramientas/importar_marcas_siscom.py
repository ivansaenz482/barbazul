#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Importa las MARCAS de SISCOM (Marca + Articulo.IDMarca) a NovaSysT.

- Actualiza products.brand en los productos existentes (por SKU).
- Llena hist_articulo_marcas (IDArticulo SISCOM -> marca) para el reporte
  de ventas historicas por marca.

Por defecto solo simula. Uso:
  python herramientas/importar_marcas_siscom.py
  python herramientas/importar_marcas_siscom.py --aplicar --database-url sqlite:///C:/ruta/local.db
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


def parsear_args():
    ap = argparse.ArgumentParser(description="Importar marcas de SISCOM a NovaSysT")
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
    marcas = {}
    for r in cur.execute("SELECT IDMarca, Nombre, Codigo FROM Marca"):
        mid = entero(r.get("IDMarca"))
        if mid is not None:
            marcas[mid] = limpiar(r.get("Nombre") or r.get("Codigo") or "", 100) or None
    filas = []
    sin_marca = 0
    for r in cur.execute("SELECT IDArticulo, Codigo, IDMarca FROM Articulo ORDER BY IDArticulo"):
        aid = entero(r.get("IDArticulo"))
        if aid is None:
            continue
        marca = marcas.get(entero(r.get("IDMarca")))
        if not marca:
            sin_marca += 1
            continue
        sku = limpiar(r.get("Codigo"), 50) or f"SIS-{aid}"
        filas.append({"legacy_id": aid, "sku": sku, "marca": marca})
    con.close()
    return {
        "filas": filas,
        "resumen": {
            "articulos_origen": len(filas) + sin_marca,
            "con_marca": len(filas),
            "sin_marca": sin_marca,
            "marcas_distintas": len({f["marca"] for f in filas}),
            "marcas_catalogo": len([m for m in marcas.values() if m]),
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
        HAM = models.HistorialArticuloMarca
        # Reemplazar tabla de marcas historicas completa (idempotente)
        db.session.query(HAM).delete()
        db.session.commit()
        filas_ham = [{"legacy_articulo_id": f["legacy_id"], "marca": f["marca"]} for f in plan["filas"]]
        for i in range(0, len(filas_ham), 1000):
            db.session.execute(HAM.__table__.insert(), filas_ham[i:i + 1000])
            db.session.commit()
            log(f"  Marcas historicas: {min(i + 1000, len(filas_ham))}/{len(filas_ham)}")

        # Actualizar products.brand por SKU
        prod_por_sku = {}
        for pid, sku in db.session.query(models.Product.product_id, models.Product.sku).all():
            if sku:
                prod_por_sku.setdefault(norm(sku), pid)
        actualizaciones = []
        no_match = []
        for f in plan["filas"]:
            pid = prod_por_sku.get(norm(f["sku"]))
            if pid:
                actualizaciones.append((pid, f["marca"]))
            else:
                no_match.append(f["sku"])
        for i in range(0, len(actualizaciones), 250):
            chunk = actualizaciones[i:i + 250]
            casos = []
            params = {}
            ids = []
            for j, (pid, marca) in enumerate(chunk):
                casos.append(f"WHEN :pid{j} THEN :marca{j}")
                params[f"pid{j}"] = pid
                params[f"marca{j}"] = marca
                ids.append(str(int(pid)))
            sql = (f"UPDATE products SET brand = CASE product_id {' '.join(casos)} ELSE brand END "
                   f"WHERE product_id IN ({','.join(ids)})")
            db.session.execute(text(sql), params)
            db.session.commit()
            log(f"  Productos actualizados: {min(i + 250, len(actualizaciones))}/{len(actualizaciones)}")

        # Validacion
        con_brand = db.session.query(db.func.count(models.Product.product_id)).filter(
            models.Product.brand.isnot(None), models.Product.brand != "").scalar() or 0
        ham_count = db.session.query(db.func.count(HAM.legacy_articulo_id)).scalar() or 0
        validacion = {
            "ok": (ham_count == len(filas_ham) and len(actualizaciones) == len(plan["filas"])),
            "marcas_historicas_target": int(ham_count),
            "productos_con_marca_target": int(con_brand),
            "productos_actualizados": len(actualizaciones),
            "productos_sin_match": len(no_match),
            "muestra_sin_match": no_match[:10],
        }
        return {"marcas_historicas_insertadas": len(filas_ham), "productos_actualizados": len(actualizaciones)}, validacion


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
    log("Leyendo marcas de SISCOM (solo lectura)...")
    plan = cargar_plan(args.origen)
    log(f"Origen leido en {(datetime.now() - t0).total_seconds():.1f}s")
    r = plan["resumen"]
    reporte = {
        "generado": datetime.now().isoformat(timespec="seconds"),
        "modo": "aplicado" if args.aplicar else "simulacion",
        "origen": args.origen,
        "destino": _url_segura(destino_url) if destino_url else "(ninguno: simulacion)",
        "resumen": r,
    }
    if args.aplicar:
        cambios, validacion = aplicar_plan(plan, args)
        reporte["cambios"] = cambios
        reporte["validacion"] = validacion
    else:
        reporte["validacion"] = None

    log("")
    log("=== MARCAS SISCOM -> NOVASYST ===")
    log(f"Modo: {reporte['modo']}")
    log(f"Articulos origen: {r['articulos_origen']} | con marca: {r['con_marca']} | sin marca: {r['sin_marca']}")
    log(f"Marcas distintas usadas: {r['marcas_distintas']} (catalogo: {r['marcas_catalogo']})")
    if args.aplicar:
        c = reporte["cambios"]; v = reporte["validacion"]
        log(f"Marcas historicas insertadas: {c['marcas_historicas_insertadas']} | productos actualizados: {c['productos_actualizados']}")
        log(f"Validacion: {'OK' if v['ok'] else 'CON DIFERENCIAS'} | productos con marca: {v['productos_con_marca_target']} | sin match: {v['productos_sin_match']}")
        if not v["ok"]:
            log(f"Detalle: {v}")
    else:
        log("MODO SIMULACION: no se escribio nada.")

    ruta = args.reporte or os.path.join(
        tempfile.gettempdir(), f"reporte_marcas_siscom_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
    Path(ruta).parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(reporte, f, ensure_ascii=False, indent=2)
    log(f"Reporte guardado en: {ruta}")
    if args.aplicar and not reporte["validacion"]["ok"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()

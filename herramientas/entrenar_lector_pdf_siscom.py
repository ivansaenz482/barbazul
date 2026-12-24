#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Prueba/entrena el lector local de PDF/OCR con las facturas de compra de SISCOM
migradas (Compra + DetalleCompra + Proveedor). Genera textos de factura con
distintos formatos y descuentos, ejecuta invoice_parser.parsear_factura y mide
la exactitud de cabecera, items y totales. Guarda un reporte JSON.

Uso: python herramientas/entrenar_lector_pdf_siscom.py [--limite 300] [--reporte ruta.json]
"""
import argparse
import json
import os
import sqlite3
import sys
import tempfile
from collections import Counter
from datetime import datetime
from pathlib import Path

ORIGEN = r"D:\MIGRACION_NOVASYST_20261222\03_datos\datos_extraidos.sqlite"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.invoice_parser import parsear_factura  # noqa: E402


def parsear_args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--origen", default=ORIGEN)
    ap.add_argument("--limite", type=int, default=0, help="0 = todas las compras")
    ap.add_argument("--reporte", default="")
    return ap.parse_args()


def _fmt_fecha(valor):
    try:
        return datetime.strptime(str(valor)[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
    except Exception:
        return datetime.now().strftime("%d/%m/%Y")


def main():
    args = parsear_args()
    con = sqlite3.connect(f"file:{args.origen.replace(os.sep, '/')}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    cur = con.cursor()
    personas = {int(r["IdPersona"]): dict(r) for r in cur.execute("SELECT IdPersona, NumeroIdentificacion, Nombres, Apellidos FROM Persona")}
    prov_persona = {int(r["IDProveedor"]): int(r["IDPersona"] or 0) for r in cur.execute("SELECT IDProveedor, IDPersona FROM Proveedor")}
    articulos = {int(r["IDArticulo"]): dict(r) for r in cur.execute("SELECT IDArticulo, Codigo, Nombre FROM Articulo")}

    compras = cur.execute("SELECT * FROM Compra ORDER BY Fecha").fetchall()
    if args.limite > 0:
        compras = compras[-args.limite:]

    total = ok_compra = ok_items = ok_total = 0
    errores = []
    for compra in compras:
        cid = int(compra["IDCompra"])
        detalles = cur.execute("SELECT * FROM DetalleCompra WHERE IDCompra=? ORDER BY Linea, IDDetalleCompra", (cid,)).fetchall()
        if not detalles:
            continue
        total += 1
        pid = int(compra["IDProveedor"] or 0)
        per = personas.get(prov_persona.get(pid, 0)) or {}
        prov_nombre = " ".join(x for x in [per.get("Nombres"), per.get("Apellidos")] if x).strip() or f"Proveedor {pid}"
        ruc = str(per.get("NumeroIdentificacion") or "")
        num = f"{(compra['SerieSecuencia'] or '001001')[:6]}-{int(compra['NumeroFacturaProveedor'] or cid):09d}"
        lineas_txt = []
        esperadas = []
        for i, d in enumerate(detalles):
            art = articulos.get(int(d["IDArticulo"] or 0)) or {}
            codigo = str(art.get("Codigo") or "").strip() or f"ART{int(d['IDArticulo'] or 0)}"
            nombre = str(art.get("Nombre") or "").strip() or codigo
            cant = float(d["Cantidad"] or 0)
            precio = float(d["PrecioCompra"] or d["CostoUnitario"] or 0)
            neto_unit = float(d["CostoUnitario"] or precio or 0)
            total_linea = round(neto_unit * cant, 2)
            if total_linea <= 0:
                continue
            desc_pct = 0.0
            if precio > 0 and neto_unit < precio:
                desc_pct = round((1 - neto_unit / precio) * 100.0, 2)
            esperadas.append({"descripcion": nombre, "codigo": codigo, "cantidad": int(round(cant)),
                              "neto": total_linea, "precio_lista": precio})
            fmt = (len(lineas_txt) + cid) % 3
            if fmt == 0:
                lineas_txt.append(f"{codigo} {nombre} {int(round(cant))} {precio:.4f} {total_linea:.2f}")
            elif fmt == 1:
                lineas_txt.append(f"{int(round(cant))} {nombre} {precio:.4f} {desc_pct:.2f}% {total_linea:.2f}")
            else:
                desc_monto = round(max(0.0, precio * cant - total_linea), 2)
                lineas_txt.append(f"{nombre} {codigo} {int(round(cant))} {precio:.4f} {desc_monto:.2f} {total_linea:.2f}")

        subtotal_esp = round(sum(e["neto"] for e in esperadas), 2)
        iva_esp = round(subtotal_esp * 0.15, 2)
        total_esp = round(subtotal_esp + iva_esp, 2)
        texto = "\n".join([
            f"RUC: {ruc}",
            f"RAZON SOCIAL: {prov_nombre}",
            f"FACTURA: {num}",
            f"FECHA EMISION: {_fmt_fecha(compra['Fecha'])}",
            "CANTIDAD DESCRIPCION P.UNIT DESCUENTO TOTAL",
            *lineas_txt,
            f"SUBTOTAL {subtotal_esp:.2f}",
            f"IVA 15% {iva_esp:.2f}",
            f"TOTAL {total_esp:.2f}",
        ])
        res = parsear_factura(texto)
        errores_compra = []
        if res["ruc"] != ruc or res["numero"] != num:
            errores_compra.append(f"cabecera ruc={res['ruc']} num={res['numero']}")
        if abs(float(res["total"]) - total_esp) > 0.05:
            errores_compra.append(f"total {res['total']} != {total_esp}")
        if not errores_compra:
            ok_compra += 1
        n_items_ok = len(res["items"]) == len(esperadas)
        if not n_items_ok:
            errores_compra.append(f"items {len(res['items'])} != {len(esperadas)}")
        else:
            ok_items += 1
            # Validar unidades y total de lineas
            uds_esp = sum(e["cantidad"] for e in esperadas)
            uds_par = sum(it["cantidad"] for it in res["items"])
            suma_esp = round(sum(e["neto"] for e in esperadas), 2)
            suma_par = round(sum(it["total_linea"] for it in res["items"]), 2)
            if uds_par != uds_esp or abs(suma_par - suma_esp) > max(0.1, suma_esp * 0.01):
                errores_compra.append(f"lineas uds {uds_par}/{uds_esp} suma {suma_par}/{suma_esp}")
            else:
                ok_total += 1
        if errores_compra:
            errores.append({"IDCompra": cid, "errores": errores_compra,
                            "items_esperados": len(esperadas), "items_leidos": len(res["items"]),
                            "muestra": [it["descripcion"] for it in res["items"][:2]]})
    con.close()

    reporte = {
        "generado": datetime.now().isoformat(timespec="seconds"),
        "origen": args.origen,
        "compras_probadas": total,
        "cabecera_ok": ok_compra,
        "items_conteo_ok": ok_items,
        "items_totales_ok": ok_total,
        "errores": errores[:20],
        "total_errores": len(errores),
    }
    ruta = args.reporte or os.path.join(tempfile.gettempdir(), "reporte_entrenamiento_lector_pdf_siscom.json")
    Path(ruta).parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(reporte, f, ensure_ascii=False, indent=2)
    print(f"Compras probadas: {total}")
    print(f"  Cabecera OK: {ok_compra}/{total}")
    print(f"  Conteo items OK: {ok_items}/{total}")
    print(f"  Unidades y totales OK: {ok_total}/{total}")
    print(f"  Errores: {len(errores)} (reporte: {ruta})")
    if errores:
        for e in errores[:5]:
            print("   -", e)


if __name__ == "__main__":
    main()

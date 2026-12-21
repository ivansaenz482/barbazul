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
                        Expense, User)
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
    unidades = sum(p.total_stock() for p in productos)
    costo = sum(p.total_stock() * float(p.cost_price or 0) for p in productos)
    venta = sum(p.total_stock() * float(p.sale_price or 0) for p in productos)
    sin_precio = sum(1 for p in productos if float(p.sale_price or 0) <= 0)
    return {
        "productos": len(productos),
        "unidades": unidades,
        "valor_al_costo": round(costo, 2),
        "valor_a_venta": round(venta, 2),
        "sin_precio_venta": sin_precio,
    }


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
        "descripcion": "Cantidad de productos, unidades y valor del inventario al costo y a la venta.",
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
    if any(k in texto for k in ["agot", "bajo", "reponer", "mas vendido", "rotacion"]):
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
        return (f"• {producto.name}: {precio_txt} · stock {producto.total_stock()}"
                + (f" · código {codigo}" if codigo else ""))

    if len(candidatos) == 1:
        producto = candidatos[0]
        precio = float(producto.sale_price or 0)
        if "stock" in texto or "hay" in texto or "disponible" in texto:
            return (f"{producto.name}: hay {producto.total_stock()} unidad(es) en stock. "
                    f"Precio: ${precio:,.2f}." if precio > 0
                    else f"{producto.name}: hay {producto.total_stock()} unidad(es), pero no tiene precio de venta.")
        if precio > 0:
            return (f"{producto.name} cuesta ${precio:,.2f}. "
                    f"Stock disponible: {producto.total_stock()}.")
        return f"{producto.name} todavía no tiene precio de venta asignado."

    return "Encontré estos productos:\n" + "\n".join(linea(p) for p in candidatos[:5])


def _demo(pregunta):
    texto = _sin_tildes(pregunta)
    hoy = fecha_local()

    if any(k in texto for k in ["como te llamas", "quien eres", "tu nombre"]):
        return ("Soy MEGAN, la asistente de NovaSysT. Te ayudo a revisar ventas, stock, "
                "clientes, compras y caja. Escríbeme tu pregunta y te respondo con los datos del sistema.")

    if any(k in texto for k in ["gracias", "muchas gracias"]):
        return "¡Con gusto! Si necesitas otra cosa, aquí estoy."

    producto = _buscar_producto_demo(pregunta)
    if producto:
        return producto

    if any(k in texto for k in ["mas vendido", "rotacion", "top", "se vende"]):
        desde, hasta, etiqueta = _periodo(texto)
        datos = productos_mas_vendidos(desde.isoformat(), hasta.isoformat(), 5)
        if not datos["productos"]:
            return f"No hay ventas registradas {etiqueta}."
        lineas = [f"• {p['producto']}: {p['unidades']} unidades (stock {p['stock_actual']})"
                  for p in datos["productos"]]
        return f"Productos más vendidos {etiqueta}:\n" + "\n".join(lineas)

    if any(k in texto for k in ["stock", "agot", "reponer", "bajo", "comprar", "inventario"]):
        if "inventario" in texto and not any(k in texto for k in ["stock", "agot", "bajo"]):
            inv = resumen_inventario()
            return (f"Inventario: {inv['productos']} productos, {inv['unidades']} unidades. "
                    f"Valor al costo {_dinero(inv['valor_al_costo'])} y a la venta "
                    f"{_dinero(inv['valor_a_venta'])}. Sin precio de venta: {inv['sin_precio_venta']}.")
        datos = productos_stock_bajo(8)
        if not datos["productos"]:
            return "No hay productos agotados ni por debajo del stock mínimo."
        lineas = [f"• {p['producto']}: {p['stock']} (mínimo {p['minimo']})" for p in datos["productos"]]
        return (f"{datos['cantidad']} producto(s) necesitan reposición:\n" + "\n".join(lineas))

    if any(k in texto for k in ["debe", "deuda", "cobrar", "cartera", "cliente"]):
        datos = saldo_clientes(8)
        if not datos["clientes"]:
            return "No hay saldos pendientes de clientes."
        lineas = [f"• {c['cliente']}: {_dinero(c['saldo'])} ({c['facturas']} factura(s))"
                  for c in datos["clientes"]]
        return (f"Total por cobrar: {_dinero(datos['total_por_cobrar'])}\n" + "\n".join(lineas))

    if any(k in texto for k in ["proveedor", "pagar", "compra", "debo"]):
        datos = compras_pendientes(8)
        if not datos["facturas"]:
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
        desde, hasta, etiqueta = _periodo(texto)
        datos = resumen_ventas(desde.isoformat(), hasta.isoformat())
        if not datos["facturas"]:
            return f"No hay ventas registradas {etiqueta}."
        return (f"Ventas {etiqueta}: {datos['facturas']} factura(s) por {_dinero(datos['total_vendido'])}.\n"
                f"• Costo: {_dinero(datos['costo'])}\n"
                f"• Utilidad bruta: {_dinero(datos['utilidad_bruta'])}\n"
                f"• Ticket promedio: {_dinero(datos['ticket_promedio'])}\n"
                f"• Por cobrar: {_dinero(datos['por_cobrar'])}")

    return (
        "Soy MEGAN. Puedo responder con tus datos reales, por ejemplo:\n"
        "• ¿Cuánto vendí hoy?\n"
        "• ¿Cuánto vendí este mes?\n"
        "• ¿Qué productos están por agotarse?\n"
        "• ¿Quién me debe más?\n"
        "• ¿Cuánto debo a proveedores?\n"
        "• ¿Cómo va la caja de hoy?\n"
        "• ¿Cuáles son los productos más vendidos?"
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

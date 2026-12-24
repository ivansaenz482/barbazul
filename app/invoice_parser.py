"""
Analiza el texto extraido de una factura (OCR/PDF) y saca cabecera e items:
proveedor, RUC, numero, fecha, subtotal, descuento, IVA, total y lineas con
descripcion, codigo, cantidad, precio, descuento y costo neto.

Es heuristico porque las facturas de distintos proveedores tienen formatos
diferentes (y a veces descuentos por linea o globales); el resultado siempre se
muestra al usuario para revisar/editar antes de confirmar la compra.
"""
import re
import unicodedata
from datetime import datetime

_NUM = re.compile(r"(?<!\S)\$?\d[\d.,]*%?(?=\s|$)")

# Palabras que indican que la linea NO es un producto (encabezados/totales).
_DUROS = [
    "subtotal", "sub total", "total", "iva", "i.v.a", "descuento", "base imponible",
    "ruc", "factura", "fecha", "clave de acceso", "autoriz", "ambiente", "razon social",
    "telefono", "celular", "correo", "www", "email", "cajero", "condicion",
    "ciudad", "provincia", "punto de emision", "establecimiento", "comprobante",
]
_SUAVES = ["cantidad", "descripcion", "precio", "valor", "unidad", "codigo", "producto",
           "p.unit", "pvp", "pvp unitario", "cant."]


def _sin_tildes(texto):
    s = unicodedata.normalize("NFKD", str(texto or "").lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def _a_float(s):
    s = re.sub(r"[^\d.,-]", "", s or "")
    if not s:
        return None
    try:
        if "," in s and "." in s:
            if s.rfind(",") > s.rfind("."):
                s = s.replace(".", "").replace(",", ".")
            else:
                s = s.replace(",", "")
        elif "," in s:
            s = s.replace(",", ".")
        return float(s)
    except ValueError:
        return None


def _montos_linea(linea):
    """Devuelve [(valor, es_porcentaje, inicio, fin)] de una linea."""
    salida = []
    for m in _NUM.finditer(linea):
        txt = m.group()
        es_pct = txt.endswith("%")
        valor = _a_float(txt)
        if valor is not None:
            salida.append((valor, es_pct, m.start(), m.end()))
    return salida


def _monto_de_linea(linea):
    """Ultimo monto (no porcentaje) de una linea."""
    vals = [v for v, pct, _i, _f in _montos_linea(linea) if not pct]
    return vals[-1] if vals else None


def _limpiar_desc(texto):
    return re.sub(r"\s+", " ", str(texto or "")).strip(" .:-|*#")


def _extraer_cabecera(texto):
    lineas = [" ".join(l.split()) for l in (texto or "").splitlines() if l.strip()]
    unido = " \n ".join(lineas)

    ruc = None
    m = re.search(r"(?:R\.?\s*U\.?\s*C\.?)\s*[:\-]?\s*(\d{13})", unido, re.I)
    if m:
        ruc = m.group(1)
    else:
        m = re.search(r"(?<!\d)(\d{13})(?!\d)", unido)
        if m:
            ruc = m.group(1)

    numero = None
    m = re.search(r"(?<!\d)(\d{3}[-\s]\d{3}[-\s]\d{9}|\d{6}[-\s]\d{6,12})(?!\d)", unido)
    if m:
        numero = m.group(1)
    if not numero:
        m = re.search(
            r"(?<![A-Za-zÁÉÍÓÚÑáéíóúñ])(?:FACTURA|FACT\.?|COMPROBANTE|NUMERO|NÚMERO|NRO\.?|N[°ºo]\.?)"
            r"\s*(?:N[°ºo]\.?|No\.?)?\s*[:#\-]?\s*([A-Za-z0-9][A-Za-z0-9\-]{2,24})", unido, re.I)
        if m and not re.match(r"^\d{1,2}[-/]\d{1,2}", m.group(1)):
            numero = m.group(1)

    fecha = None
    for cand in lineas:
        if "fecha" not in _sin_tildes(cand):
            continue
        m = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", cand)
        if m:
            fecha = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
            break
        m = re.search(r"(\d{1,2})[-/](\d{1,2})[-/](\d{2,4})", cand)
        if m:
            y = int(m.group(3))
            if y < 100:
                y += 2000
            fecha = f"{y:04d}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
            break
    if not fecha:
        m = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", unido)
        if m:
            fecha = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"

    proveedor = ""
    for i, cand in enumerate(lineas):
        key = _sin_tildes(cand)
        if any(k in key for k in ("razon social", "nombre comercial", "proveedor:", "emisor:")):
            val = re.split(r":", cand, 1)[1] if ":" in cand else cand
            if val.strip():
                proveedor = _limpiar_desc(val)
                break
    if not proveedor:
        for cand in lineas[:12]:
            key = _sin_tildes(cand)
            if any(k in key for k in ("factura", "ruc", "fecha", "autoriz", "clave", "ambiente",
                                      "establecimiento", "punto de emision", "telefono",
                                      "direccion", "email", "correo", "www")):
                continue
            if len(cand) >= 4 and re.search(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]{3}", cand):
                proveedor = _limpiar_desc(cand)
                break

    subtotal = descuento = iva = total = None
    for cand in lineas:
        key = _sin_tildes(cand)
        if "subtotal" in key or "sub total" in key:
            val = _monto_de_linea(cand)
            if val is not None:
                subtotal = val
        elif "descuento" in key:
            val = _monto_de_linea(cand)
            if val is not None:
                descuento = (descuento or 0.0) + val
        elif re.search(r"\biva\b|\bi\.v\.a\b", key):
            val = _monto_de_linea(cand)
            if val is not None and val > 0:
                iva = val
        elif "total" in key and "subtotal" not in key:
            val = _monto_de_linea(cand)
            if val is not None:
                if any(k in key for k in ("pagar", "factura", "importe", "valor total")) or total is None:
                    total = val
                else:
                    total = val
    return {
        "proveedor": proveedor[:150], "ruc": ruc or "", "numero": (numero or "")[:50],
        "fecha": fecha or "", "subtotal": subtotal, "descuento": round(descuento or 0.0, 2),
        "iva": iva, "total": total,
    }


def parsear_items(texto):
    """Devuelve lista de dicts con descripcion, codigo, cantidad, costo neto y descuento."""
    resultados = []
    for linea in (texto or "").splitlines():
        l = " ".join(linea.split())
        if len(l) < 4:
            continue
        low = _sin_tildes(l)
        if any(p in low for p in _DUROS):
            continue
        if sum(1 for p in _SUAVES if p in low) >= 2:
            continue

        montos = _montos_linea(l)
        if len(montos) < 3:
            continue
        pct_linea = None
        for val, es_pct, _s, _e in montos:
            if es_pct and 0 < val <= 100:
                pct_linea = val
                break
        no_pct = [m for m in montos if not m[1]]
        if len(no_pct) < 3:
            continue
        last_idx = len(no_pct) - 1
        total_val = no_pct[last_idx][0]
        if total_val <= 0:
            continue

        # Buscar la mejor combinacion (cantidad entera, precio unitario, descuento)
        mejor = None
        for qi, (qval, _qp, qs, qe) in enumerate(no_pct[:-1]):
            txtq = l[qs:qe].replace("$", "").strip()
            if "." in txtq or "," in txtq or not (1 <= qval <= 100000):
                continue
            qty = int(qval)
            for pi in range(max(qi + 1, last_idx - 3), last_idx):
                pval, _pp, ps, pe = no_pct[pi]
                if pval <= 0:
                    continue
                price = pval
                between = [v for v, _p, _s, _e in no_pct[pi + 1:last_idx]]
                suma_entre = sum(between)
                opciones = []
                if pct_linea is not None:
                    opciones.append((0, price * qty * (1 - pct_linea / 100.0) - suma_entre, -qi))
                    if between:
                        opciones.append((0, price * qty * (1 - pct_linea / 100.0), -qi))
                else:
                    opciones.append((0, price * qty - suma_entre, -qi))
                    if not between and price * qty > 0:
                        implied = price * qty - total_val
                        ratio = implied / (price * qty)
                        if 0 <= ratio <= 0.92:
                            opciones.append((1, total_val, -qi))
                for tier, esperado, pref in opciones:
                    error = abs(esperado - total_val)
                    if tier == 0 and error > max(0.03, total_val * 0.005):
                        continue
                    clave = (tier, round(error, 4), pref)
                    if mejor is None or clave < mejor[0]:
                        mejor = (clave, qi, pi, qty, price, suma_entre)
        if mejor is None:
            continue
        _clave, qi, pi, cantidad, precio_lista, desc_entre = mejor
        qs, qe = no_pct[qi][2], no_pct[qi][3]
        ps, pe = no_pct[pi][2], no_pct[pi][3]

        # Descripcion / codigo segun donde quedo la cantidad en la linea
        prefijo = _limpiar_desc(l[:qs])
        medio = _limpiar_desc(l[qe:ps])
        codigo = ""
        if not prefijo:
            # formato: cantidad descripcion precio ...
            desc_txt = medio
        elif not medio:
            # formato: codigo descripcion cantidad precio ...
            desc_txt = prefijo
        else:
            # formato: descripcion [codigo] cantidad precio ...
            desc_txt = prefijo

        partes = desc_txt.split()
        if partes and any(ch.isdigit() for ch in partes[0]) and len(partes[0]) <= 20 and len(partes) > 1:
            codigo = partes[0]
            desc_txt = " ".join(partes[1:]).strip() or desc_txt
        elif partes and len(partes) > 1 and any(ch.isdigit() for ch in partes[-1]) and len(partes[-1]) <= 20:
            codigo = partes[-1]
            desc_txt = " ".join(partes[:-1]).strip() or desc_txt
        if not medio and prefijo:
            # en formato codigo desc cantidad, el codigo ya se separo como primera palabra
            pass
        if not desc_txt:
            desc_txt = codigo or "Producto"
        if not codigo and partes and len(partes) == 1 and any(ch.isdigit() for ch in partes[0]):
            codigo = partes[0]

        esperado_sin = precio_lista * cantidad
        if pct_linea is not None:
            total_linea = total_val
            desc_monto = max(0.0, esperado_sin - total_linea)
            desc_pct = pct_linea
        else:
            total_linea = total_val
            desc_monto = max(0.0, esperado_sin - total_linea)
            desc_pct = round(desc_monto / esperado_sin * 100.0, 2) if esperado_sin > 0 else 0.0
        neto = total_linea / cantidad if cantidad else total_linea
        if neto <= 0:
            continue
        resultados.append({
            "descripcion": desc_txt[:150],
            "codigo": codigo[:50],
            "cantidad": max(1, cantidad),
            "costo": round(float(neto), 4),
            "precio_unitario": round(float(neto), 4),
            "precio_lista": round(float(precio_lista), 4),
            "descuento_pct": round(float(desc_pct or 0), 2),
            "descuento_monto": round(float(desc_monto or 0), 2),
            "subtotal_linea": round(float(esperado_sin), 2),
            "total_linea": round(float(total_linea), 2),
        })
    return resultados


def parsear_factura(texto):
    """Devuelve cabecera + items detectados en el texto de una factura."""
    cab = _extraer_cabecera(texto)
    items = parsear_items(texto)
    suma_sub = round(sum(i.get("subtotal_linea", i.get("total_linea", 0)) for i in items), 2)
    suma_lineas = round(sum(i.get("total_linea", 0) for i in items), 2)
    suma_desc = round(sum(i.get("descuento_monto", 0) for i in items), 2)
    subtotal = cab["subtotal"]
    if subtotal is None or subtotal <= 0:
        subtotal = suma_lineas
    total = cab["total"]
    iva = cab["iva"]
    if total is None or total <= 0:
        if iva is None:
            iva = round(subtotal * 0.15, 2)
        total = round(subtotal + iva, 2)
    if iva is None:
        iva = round(max(0.0, total - subtotal), 2)
    iva_pct = round((iva / subtotal * 100.0), 2) if subtotal > 0 and iva > 0 else 0.0
    cab.update({
        "items": items, "subtotal": round(float(subtotal), 2),
        "descuento": round(float(cab["descuento"] or suma_desc), 2),
        "iva": round(float(iva), 2), "iva_pct": iva_pct,
        "total": round(float(total), 2),
        "suma_lineas": suma_lineas, "suma_subtotal": suma_sub,
    })
    return cab

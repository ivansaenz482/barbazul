from functools import wraps
import os
from datetime import datetime, timezone, timedelta
from flask import abort
from flask_login import current_user
import barcode
from barcode.writer import SVGWriter

# Opciones del color de fondo de la interfaz (clave -> etiqueta, color de muestra)
FONDOS_SISTEMA = {
    "claro": {"label": "Claro", "preview": "#eef1f5"},
    "azul": {"label": "Azul suave", "preview": "#e6f2fb"},
    "verde": {"label": "Verde menta", "preview": "#e8f5ee"},
    "gris": {"label": "Gris perla", "preview": "#eceff3"},
    "lavanda": {"label": "Lavanda", "preview": "#f0ecf9"},
    "melocoton": {"label": "Melocotón", "preview": "#fbefe6"},
}

# Paleta de colores de usuario/caja (opcion 1: elegir de la paleta; opcion 2: color personalizado)
PALETA_COLORES = [
    ("#0e7490", "Turquesa"),
    ("#2563eb", "Azul"),
    ("#7c3aed", "Violeta"),
    ("#db2777", "Rosa"),
    ("#dc2626", "Rojo"),
    ("#ea580c", "Naranja"),
    ("#ca8a04", "Dorado"),
    ("#16a34a", "Verde"),
    ("#0f766e", "Esmeralda"),
    ("#475569", "Gris azulado"),
    ("#92400e", "Marrón"),
    ("#111827", "Negro"),
]


def normalizar_color(valor):
    """Devuelve un color #RRGGBB valido o None."""
    import re
    texto = str(valor or "").strip()
    if re.fullmatch(r"#[0-9a-fA-F]{6}", texto):
        return texto.lower()
    return None


def _rgb(hex_color):
    c = normalizar_color(hex_color) or "#0e7490"
    return int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)


def oscurecer_color(hex_color, factor=0.6):
    """Oscurece un color mezclandolo con negro (factor 0..1)."""
    r, g, b = _rgb(hex_color)
    r, g, b = int(r * factor), int(g * factor), int(b * factor)
    return f"#{r:02x}{g:02x}{b:02x}"


def color_contraste(hex_color):
    """Texto blanco u oscuro segun la luminosidad del fondo."""
    r, g, b = _rgb(hex_color)
    lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
    return "#ffffff" if lum < 0.62 else "#0b1f2a"


def rgba_color(hex_color, alpha=0.14):
    r, g, b = _rgb(hex_color)
    return f"rgba({r}, {g}, {b}, {alpha})"


def datos_color(hex_color):
    """Diccionario de variables CSS derivadas de un color de usuario/caja."""
    color = normalizar_color(hex_color)
    if not color:
        return None
    oscuro = oscurecer_color(color, 0.58)
    return {
        "hex": color,
        "oscuro": oscuro,
        "texto": color_contraste(oscuro),
        "suave": rgba_color(color, 0.14),
        "borde": rgba_color(color, 0.35),
    }


def ahora_local():
    """Hora actual en la zona horaria del negocio (Ecuador = UTC-5 por defecto)."""
    try:
        from flask import current_app
        offset = int(current_app.config.get("TIMEZONE_OFFSET", -5))
    except Exception:
        offset = -5
    return datetime.now(timezone(timedelta(hours=offset)))


def hora_local():
    """Hora (time) actual local, sin zona ni microsegundos, para guardar en la BD."""
    return ahora_local().time().replace(microsecond=0, tzinfo=None)


def fecha_local():
    """Fecha (date) actual local del negocio."""
    return ahora_local().date()


def resolver_ruta_upload(ruta_guardada, carpeta_actual):
    """
    Devuelve la ruta real de un archivo subido.
    Si la ruta guardada ya no existe (por ejemplo, al copiar el proyecto a otra
    computadora), busca el archivo por su nombre dentro de la carpeta actual.
    Devuelve None si no se encuentra.
    """
    if not ruta_guardada:
        return None
    if os.path.isfile(ruta_guardada):
        return ruta_guardada
    if carpeta_actual:
        candidato = os.path.join(carpeta_actual, os.path.basename(ruta_guardada))
        if os.path.isfile(candidato):
            return candidato
    return None


def datos_empresa_desde_sri(cfg, base=None):
    """Arma el diccionario de la empresa emisora para plantillas (recibo/detalle)."""
    datos = dict(base or {})
    if not cfg:
        return datos
    datos.update({
        "nombre": cfg.razon_social or datos.get("nombre", ""),
        "ruc": cfg.ruc or datos.get("ruc", ""),
        "direccion": cfg.direccion_matriz or datos.get("direccion", ""),
        "telefono": cfg.telefono or datos.get("telefono", ""),
        "email": cfg.email or datos.get("email", ""),
        "nombre_comercial": cfg.nombre_comercial or datos.get("nombre_comercial", ""),
        "establecimiento": cfg.establecimiento or datos.get("establecimiento", "001"),
        "punto_emision": cfg.punto_emision or datos.get("punto_emision", "001"),
    })
    return datos


def logo_emisor_url(cfg):
    """URL del logo propio de un emisor/RUC, o None si no tiene logo disponible."""
    try:
        if not cfg or not getattr(cfg, "logo_path", None):
            return None
        from flask import url_for, current_app
        if resolver_ruta_upload(cfg.logo_path, current_app.config["LOGO_FOLDER"]):
            return url_for("sri.sri_config_logo", emisor_id=cfg.id)
    except Exception:  # noqa: BLE001
        pass
    return None


def role_required(*allowed_roles):
    """
    Uso:
        @role_required("administrador")
        def vista_solo_admin(): ...

        @role_required("administrador", "personal")
        def vista_para_ambos(): ...
    """
    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                abort(401)
            if current_user.role.role_name not in allowed_roles:
                abort(403)  # Prohibido: no tiene el rol necesario
            return f(*args, **kwargs)
        return wrapped
    return decorator


def perm_required(perm_check):
    """
    Verifica un permiso granular del usuario.
    - Si es administrador, siempre permite.
    - Si perm_check es un string, lo interpreta como atributo/método del User
      (ej. "can_view_inventario", "can_edit_stock", "perm_inventario").
    - Si es callable, lo ejecuta con el usuario.

    Uso:
        @perm_required("can_view_inventario")
        @perm_required("can_edit_stock")
        @perm_required("can_view_reporte_caja")
    """
    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                abort(401)
            if current_user.is_admin():
                return f(*args, **kwargs)
            # perm_check puede ser el nombre de un método/attr del User
            if isinstance(perm_check, str):
                attr = getattr(current_user, perm_check, None)
                if callable(attr):
                    if attr():
                        return f(*args, **kwargs)
                elif attr:
                    return f(*args, **kwargs)
            elif callable(perm_check):
                if perm_check(current_user):
                    return f(*args, **kwargs)
            abort(403)
        return wrapped
    return decorator


def _digito_control_ean13(codigo12):
    """Calcula el digito de control de un codigo EAN-13 (primeros 12 digitos).

    Los pesos van de izquierda a derecha 1, 3, 1, 3... (el ultimo digito del
    cuerpo tiene peso 3). Antes estaban invertidos y generaba codigos invalidos.
    """
    total = sum((1 if i % 2 == 0 else 3) * int(c) for i, c in enumerate(codigo12))
    return (10 - total % 10) % 10


def _ean13_valido(codigo):
    """True si el codigo es un EAN-13 de 13 digitos con digito verificador correcto."""
    return (
        len(codigo) == 13
        and codigo.isdigit()
        and str(_digito_control_ean13(codigo[:12])) == codigo[12]
    )


def generar_ean13(base):
    """
    Genera un codigo EAN-13 unico y valido a partir de un numero base.
    Usa el prefijo 786 (Ecuador) + 9 digitos del numero, y calcula el digito de control.
    Ej: base=15 -> '786000000015' + digito control.
    """
    prefijo = "786"
    cuerpo = str(int(base) % 1000000000).zfill(9)
    codigo12 = prefijo + cuerpo
    return codigo12 + str(_digito_control_ean13(codigo12))


def _svg_texto_alineado(svg, codigo, alto):
    """Dibuja el numero dentro del SVG, justo debajo y del ancho exacto de las barras.

    Asi los digitos quedan alineados con el codigo de barras sin importar como se
    escale la etiqueta al imprimir.
    """
    import html as _html
    import re as _re

    rects = _re.findall(
        r'<rect\s+x="([\d.]+)mm"\s+y="([\d.]+)mm"\s+width="([\d.]+)mm"\s+height="([\d.]+)mm"\s+style="fill:black;"',
        svg,
    )
    if not rects:
        return svg
    x_min = min(float(x) for x, _y, _w, _h in rects)
    x_max = max(float(x) + float(w) for x, _y, w, _h in rects)
    y_max = max(float(y) + float(h) for _x, y, _w, h in rects)
    ancho_barras = max(1.0, x_max - x_min)
    centro = (x_min + x_max) / 2.0

    fuente_mm = 2.15 if alto <= 9 else 3.0
    separacion = 0.45
    nueva_altura = y_max + separacion + fuente_mm + 0.35
    y_texto = y_max + separacion + fuente_mm * 0.88

    svg = _re.sub(
        r'(<svg[^>]*\bheight=")[\d.]+(mm")',
        lambda m: f"{m.group(1)}{nueva_altura:.3f}{m.group(2)}",
        svg,
        count=1,
    )
    texto = (
        f'<text x="{centro:.3f}mm" y="{y_texto:.3f}mm" '
        f'textLength="{ancho_barras:.3f}mm" lengthAdjust="spacing" '
        f'style="fill:black;font-family:Arial,Helvetica,sans-serif;'
        f'font-size:{fuente_mm:.2f}mm;font-weight:700;text-anchor:middle;">'
        f'{_html.escape(str(codigo))}</text>'
    )
    if "</g>" in svg:
        svg = svg.replace("</g>", texto + "\n</g>", 1)
    else:
        svg = svg.replace("</svg>", texto + "\n</svg>", 1)
    return svg


def generar_barcode_svg(codigo, incluir_texto=True, alto=12, texto_etiqueta=False, quiet_zone=None):
    """
    Genera la imagen SVG de un codigo de barras.
    Usa EAN-13 SOLO si el codigo tiene 13 digitos y su digito verificador es correcto;
    en cualquier otro caso usa Code 128 con el codigo literal (asi lo escaneado
    siempre coincide con lo impreso).
    texto_etiqueta=True dibuja el numero alineado al ancho exacto de las barras
    (para etiquetas impresas).
    Devuelve el SVG como string (listo para embeder con |safe) o None si no se puede.
    """
    codigo = str(codigo or "").strip()
    if not codigo:
        return None
    opciones = {
        "write_text": bool(incluir_texto) and not bool(texto_etiqueta),
        "module_width": 0.22,
        "module_height": alto,
    }
    if quiet_zone is not None:
        opciones["quiet_zone"] = quiet_zone

    svg = None
    if _ean13_valido(codigo):
        try:
            svg = barcode.get("ean13", codigo, writer=SVGWriter()).render(opciones).decode("utf-8")
        except Exception:
            svg = None
    if svg is None:
        try:
            svg = barcode.get("code128", codigo, writer=SVGWriter()).render(opciones).decode("utf-8")
        except Exception:
            return None

    if texto_etiqueta:
        svg = _svg_texto_alineado(svg, codigo, alto)
    # viewBox + unidades sin "mm" en el contenido permiten escalar el SVG al tamano exacto de la etiqueta
    try:
        import re as _re
        m = _re.search(r'<svg[^>]*\bwidth="([\d.]+)mm"[^>]*\bheight="([\d.]+)mm"', svg)
        if m and 'viewBox=' not in svg:
            svg = _re.sub(
                r'<svg\b',
                f'<svg viewBox="0 0 {m.group(1)} {m.group(2)}" preserveAspectRatio="none"',
                svg, count=1,
            )
            head_end = svg.index('>', svg.index('<svg')) + 1
            head = svg[:head_end]
            body = _re.sub(r'="([\d.]+)mm"', r'="\1"', svg[head_end:])
            svg = head + body
    except Exception:  # noqa: BLE001
        pass
    return svg


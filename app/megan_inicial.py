"""
Paquete inicial de respuestas para MEGAN.

Son respuestas aprobadas por el negocio sobre el uso del sistema y datos de la
empresa. Se cargan una sola vez (idempotente): si la pregunta ya existe, no se
duplica.
"""

RESPUESTAS = [
    # --- Uso del sistema ---
    ("¿Cómo hago una factura?",
     "Entra a Caja, escanea o busca el producto, elige el cliente y el documento Factura. "
     "Pulsa Cobrar. Atajos: F2 para buscar y F4 para cobrar. Si pagan en efectivo, "
     "escribe lo recibido para calcular el vuelto."),
    ("¿Cómo registro una compra?",
     "Entra a Compras y usa una de estas opciones: + Nueva Factura (manual), "
     "Importar SRI (XML del proveedor) o Factura por foto. Revisa los totales y confirma "
     "para sumar el stock."),
    ("¿Cómo imprimo etiquetas de código de barras?",
     "Abre la compra en Compras y pulsa Etiquetas. Sale una etiqueta por unidad comprada. "
     "Para la Zebra ZD220 elige 50 × 25 mm y escala 100 %."),
    ("¿Cómo cierro la caja?",
     "Ve a Cajas, elige la fecha y cuenta los billetes y monedas en el arqueo. El total pasa "
     "al cierre. Si falta o sobra dinero, escribe una nota que justifique la diferencia."),
    ("¿Por qué no puedo vender un producto?",
     "Puede estar sin precio de venta o sin stock. Asígnale precio en Productos (o desde la "
     "compra) y revisa el stock de la bodega donde estás vendiendo."),
    ("¿Cómo importo las facturas del SRI?",
     "Ve a Compras → Importar SRI. Sube el ZIP o los XML de comprobantes recibidos, revisa "
     "la vista previa y confirma. El sistema evita duplicados por clave de acceso."),
    ("¿Cómo leo una factura por foto?",
     "Ve a Compras → Factura por foto. Necesita la clave AI_API_KEY configurada. Sube la "
     "foto, revisa los datos que propone la IA y guarda la compra."),
    ("¿Cómo reviso las facturas que llegan por correo?",
     "Ve a Compras → Correo de proveedores y pulsa Revisar correo ahora. Las facturas "
     "pendientes aparecen en la bandeja para revisar e importar."),
    ("¿Cómo veo qué productos comprar?",
     "Ve a Compras → Sugerencia de compras. Ajusta días de ventas, cobertura y días de "
     "entrega; el sistema calcula las cantidades según la rotación y el stock."),
    ("¿Cómo hago un respaldo?",
     "Ve a Administración → Respaldos y pulsa Generar respaldo ahora. Descarga el archivo y "
     "guárdalo fuera del sistema."),
    ("¿Cómo dejo el sistema en cero?",
     "Ve a Administración → Respaldos → Dejar el sistema en cero. Descarga el respaldo, "
     "escribe BORRAR y confirma. Se conservan usuarios, empresa, logo y configuración SRI."),
    ("¿Cómo marco la asistencia del personal?",
     "Ve a RRHH → QR de Asistencia. El empleado escanea el QR, escribe su PIN y marca "
     "entrada, salida a almorzar, regreso y salida."),
    ("¿Cómo calculo la nómina?",
     "Ve a RRHH → Nómina, elige el período y revisa faltas, horas extra y adelantos. "
     "Los pagos se registran como gastos de sueldos."),
    ("¿Quién eres?",
     "Soy MEGAN, la asistente de NovaSysT. Te ayudo con ventas, stock, clientes, compras, "
     "caja y con el uso del sistema."),
    ("¿Cómo te enseño una respuesta?",
     "Ve a Administración → MEGAN (aprendizaje), escribe la pregunta y la respuesta. "
     "También puedes calificar cada respuesta con 👍 o 👎 para que mejore."),

    # --- Datos de la empresa ---
    ("¿Cuál es el RUC de la empresa?",
     "SALINAS ESCOBAR IRMA LILIANA — RUC 1803620234001."),
    ("¿Cuál es el nombre comercial?",
     "E&S MOTOR PART'S."),
    ("¿Cuál es la dirección de la empresa?",
     "CCOP. FICOA DE MONTALVO SOLAR 3 Y SN, PASCUALES, GUAYAQUIL, GUAYAS."),
    ("¿Cuál es el teléfono de la empresa?",
     "0999465162."),
    ("¿Qué vende el negocio?",
     "Repuestos y accesorios automotrices."),

    # --- Políticas: completar con la información real ---
    ("¿Cuál es el horario de atención?",
     "⚠ Por confirmar. Edita esta respuesta en Administración → MEGAN (aprendizaje) "
     "con el horario real del negocio."),
    ("¿Qué garantía tienen los productos?",
     "⚠ Por confirmar. Edita esta respuesta en Administración → MEGAN (aprendizaje) "
     "con la política de garantía real."),
    ("¿Hacen envíos o entregas a domicilio?",
     "⚠ Por confirmar. Edita esta respuesta en Administración → MEGAN (aprendizaje) "
     "con la política de envíos real."),
    ("¿Cómo son las devoluciones?",
     "⚠ Por confirmar. Edita esta respuesta en Administración → MEGAN (aprendizaje) "
     "con la política de devoluciones real."),
    ("¿Qué formas de pago aceptan?",
     "El sistema registra efectivo, tarjeta, transferencia y cheque. "
     "⚠ Confirma en MEGAN (aprendizaje) cuáles aplican realmente en el negocio."),
]


def cargar(usuario_id=None):
    """Carga las respuestas que falten. Devuelve (nuevas, existentes)."""
    from app.extensions import db
    from app.ia import normalizar_pregunta
    from app.models import AsistenteConocimiento

    existentes = {normalizar_pregunta(c.pregunta) for c in AsistenteConocimiento.query.all()}
    nuevas = 0
    for pregunta, respuesta in RESPUESTAS:
        clave = normalizar_pregunta(pregunta)
        if clave in existentes:
            continue
        db.session.add(AsistenteConocimiento(
            pregunta=pregunta[:300],
            respuesta=respuesta,
            activo=True,
            creado_por=usuario_id,
        ))
        existentes.add(clave)
        nuevas += 1
    db.session.commit()
    return nuevas, len(RESPUESTAS) - nuevas

"""
Paquete inicial de respuestas para MEGAN.

Son respuestas aprobadas por el negocio sobre el uso del sistema y datos de la
empresa. Se cargan una sola vez (idempotente): si la pregunta ya existe, no se
duplica.
"""

RESPUESTAS = [
    # --- Uso del sistema ---
    ("¿Cómo hago una factura?",
     "Entra a Ventas → Caja, escanea o busca el producto y agrégalo a Productos a facturar. "
     "Por defecto el cliente es Consumidor Final; si piden con datos usa Buscar cliente o Agregar cliente. "
     "El vendedor en caja se asigna solo (tu usuario o Administrador). Elige Documento → Factura y el "
     "RUC para facturar (Irma o Santiago). Elige la forma de pago (Efectivo, Tarjeta Débito/Crédito o "
     "Transferencia) y pulsa Cobrar (F4). Luego imprime o envía el recibo por WhatsApp."),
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
     "Ve a Inventario → Pedido sugerido por proveedor. El sistema usa el stock actual (Local + Matriz), "
     "el stock mínimo/máximo y las ventas del historial SISCOM 2026. Puedes filtrar por proveedor, categoría, "
     "periodo (30/90/180 días o año 2026), cobertura (15/30/45/60 días) y ajustar cantidades antes de crear el pedido."),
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
     "Hay dos RUC/emisores: SALINAS ESCOBAR IRMA LILIANA — RUC 1803620234001 (E&S MOTOR PART'S, "
     "predeterminado) y ESPINOZA VEGA WILSON SANTIAGO — RUC 0919263608001."),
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
     "En Caja puedes cobrar con Efectivo (calcula el vuelto), Tarjeta (debes elegir Débito o Crédito) "
     "y Transferencia. También puedes registrar ventas a Crédito, pero requieren un cliente registrado. "
     "El panel Caja Total separa Efectivo, Tarjeta Débito, Tarjeta Crédito, Transferencia y Crédito."),

    # --- Funciones nuevas de Caja, SRI e historial ---
    ("¿Cómo busco o agrego un cliente en Caja?",
     "En Caja el cliente por defecto es Consumidor Final. Si piden con datos pulsa Buscar cliente "
     "(por nombre, cédula/RUC o teléfono) o Agregar cliente para crearlo rápido y continuar la venta. "
     "Si la cédula ya existe, el sistema avisa para que lo busques y lo selecciones."),
    ("¿Cómo cobro con tarjeta de débito o crédito?",
     "En Caja elige la forma de pago Tarjeta y luego pulsa Débito o Crédito (es obligatorio elegir uno). "
     "El sistema guarda el tipo de tarjeta y lo muestra en el recibo, en el detalle de la venta y en Caja Total."),
    ("¿Quién es el vendedor en caja?",
     "El campo Vendedor en caja es automático: si entra un usuario normal sale ese usuario/vendedor; "
     "si entra el administrador sale Administrador. No se puede escoger otro vendedor desde Caja. "
     "El botón Vendedor / comisiones muestra solo el vendedor de esa caja."),
    ("¿Cómo funciona el multi-RUC?",
     "En Configuración SRI hay dos emisores: Irma (RUC 1803620234001, serie 001-002, Producción, "
     "secuencial 32285, predeterminada) y Santiago (RUC 0919263608001, serie 001-002, Producción, "
     "secuencial 19190). Ambos tienen certificado cargado. En Caja, al elegir Factura, escoge el RUC para facturar."),
    ("¿Cómo consulto el historial de ventas SISCOM?",
     "Ve a Ventas → Historial de Ventas (SISCOM). Puedes filtrar por RUC/emisor, documento, estado "
     "(activas, anuladas, inactivas o todas), vendedor, fechas y buscar por cliente, cédula, número o clave. "
     "Haz clic en Ver para revisar productos, pagos y datos SRI. No afecta caja ni stock actuales."),
    ("¿Cómo consulto el historial de compras SISCOM?",
     "Ve a Inventario → Historial de Compras (SISCOM). Filtra por estado, fechas o proveedor y abre Ver "
     "para revisar productos, pagos y saldos. Está en tablas separadas y no afecta el inventario actual."),
    ("¿Cómo funciona el pedido sugerido por proveedor?",
     "Ve a Inventario → Pedido sugerido por proveedor. Calcula cuánto pedir según stock actual (Local + Matriz), "
     "stock mínimo/máximo y ventas del historial SISCOM 2026. Ajusta el periodo de ventas y la cobertura; "
     "puedes editar cantidades y costos y crear el pedido a cada proveedor."),
    ("¿Cuáles son las bodegas del sistema?",
     "Hay dos bodegas base: Bodega Local (stock local) y Bodega Matriz (stock matriz). Cada producto tiene "
     "stock independiente en ambas. En SISCOM correspondían a LOCAL y BODEGA. Las sucursales adicionales "
     "se crean en Clientes → Bodegas / Locales."),
    ("¿Los productos se borran?",
     "No. Un producto solo se puede archivar (eliminar del catálogo) cuando su stock total es 0; se conserva "
     "su historial de ventas, compras, movimientos y kardex. Puedes verlo en Productos → Ver archivados."),
    ("¿Cómo busco una categoría?",
     "Ve a Inventario → Categorías y usa el buscador por nombre o descripción. También puedes crear, editar "
     "o eliminar categorías sin productos asociados."),
    ("¿Cómo configuro la impresora y el escáner?",
     "El escáner debe estar en modo USB HID/teclado con sufijo Enter: en Caja pulsa F2, escanea y el producto "
     "se agrega; F4 para cobrar. La impresora térmica se instala con su driver en Windows (papel 80 mm, "
     "márgenes ninguno, escala 100 %). Para impresión automática usa Chrome/Edge con --kiosk-printing y la "
     "térmica como predeterminada. El detalle está en la Guía de impresora y escáner."),
    ("¿Cómo reviso las facturas electrónicas, XML y RIDE?",
     "Ve a Ventas → Facturas SRI. Desde ahí puedes ver el estado (pendiente, autorizada, rechazada), abrir "
     "Ver XML en el navegador, descargar/imprimir el RIDE y autorizar o enviar según corresponda. Las notas "
     "de crédito están en Administración → Notas de Crédito."),
    ("¿El historial SISCOM afecta mi caja o mi stock?",
     "No. Las ventas y compras históricas de SISCOM 2026 están en tablas separadas (hist_ventas, "
     "hist_venta_detalles, hist_venta_pagos, hist_compras, etc.). No cambian stock, caja, secuenciales SRI "
     "ni las ventas o compras nuevas de NovaSysT."),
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

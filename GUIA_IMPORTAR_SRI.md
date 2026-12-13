# Importar facturas de compra desde el SRI (XML)

El SRI **no tiene una API** para que un sistema externo liste los comprobantes
recibidos. El camino confiable es descargar los XML desde SRI en línea y subirlos
a NovaSysT. El XML trae los valores exactos: sin OCR, sin errores de decimales.

---

## 1. Descargar los XML del SRI

1. Entra a **https://srienlinea.sri.gob.ec** con el RUC y la clave del contribuyente.
2. Ve a **Facturación Electrónica → Comprobantes electrónicos recibidos**.
3. Selecciona el período (por ejemplo, el mes) y descarga los **XML**.
   Normalmente se descarga un **ZIP** con todas las facturas.
4. No hace falta descargar los PDF: el sistema solo necesita los XML.

> El SRI entrega el XML **dentro de `<autorizacion>`** (con la factura en
> `<comprobante>`). NovaSysT lo acepta tal cual, sin convertirlo.

---

## 2. Importar en NovaSysT

**Compras → Importar facturas SRI**

1. Sube el **ZIP** (o varios XML sueltos de correos de proveedores).
2. El sistema lee cada factura y muestra una **vista previa**:
   - Proveedor (RUC y razón social) — se crea si no existe.
   - Número, fecha y **clave de acceso**.
   - **Subtotal, IVA y total exactos del XML.**
   - Líneas con su código y si el producto **ya existe** o es **nuevo**.
   - Advertencias (cantidades con decimales, ICE, propina, etc.).
3. Desmarca las facturas que no quieras y elige la **bodega destino**.
4. **Importar seleccionadas**.

Al terminar verás el resultado con enlaces a:
- **Ver compra** (para pagos)
- **Etiquetas** (para imprimir los códigos de barras de lo que ingresó)

---

## 3. Qué hace el sistema con los datos

| Dato del XML | Uso en NovaSysT |
|---|---|
| RUC + razón social del emisor | Proveedor (se crea si no existe) |
| Estab-pto-secuencial | Número de factura |
| Fecha de emisión | Fecha de la compra |
| totalSinImpuestos | Subtotal de la compra |
| totalConImpuestos (IVA) | IVA |
| importeTotal | Total a pagar |
| claveAcceso | Anti-duplicados y respaldo del XML |
| Código + descripción | Búsqueda del producto (SKU / código de barras / nombre) |
| Cantidad y precio unitario | Entrada de stock y costo del producto |

- La compra queda **Pendiente de pago** (registras el pago después).
- Los productos nuevos se crean con **precio de venta pendiente**.
- El **costo se guarda sin IVA** (el IVA va al total de la compra).
- Si la factura trae **plazo** (30/60/90 días), se registra como crédito con su vencimiento.

---

## 4. Reglas y casos especiales

- **Antiduplicados:** por la clave de acceso de 49 dígitos. Si vuelves a subir el
  mismo ZIP, la factura aparece como “Ya está registrada” y no se puede seleccionar.
- **Cantidades con decimales:** el inventario maneja unidades enteras. Si el
  proveedor facturó 1,5 kg, se ajusta a 2 unidades y se recalcula el costo unitario
  para que el total de la línea coincida con el XML. Queda una advertencia visible.
- **Descuentos por línea:** se reflejan en el costo unitario (se guardan hasta 4
  decimales para que las líneas cuadren con el XML).
- **Diferencia de 1 centavo:** algunos proveedores tienen una diferencia de redondeo
  entre la suma de líneas y el subtotal. Se usa el **subtotal del SRI** y el detalle
  muestra un aviso con la diferencia.
- **ICE, propina o moneda distinta:** se muestran como advertencia; el total del SRI
  manda.
- **Notas de crédito o retenciones:** se ignoran en esta pantalla (solo facturas 01).
- **XML dañados o con DTD/entidades:** se rechazan por seguridad.

---

## 5. Recomendaciones

1. Importa **una vez al mes** (o cada semana) para no acumular.
2. Antes de vender, asigna precio a los productos nuevos (la compra te avisa).
3. Revisa las advertencias de cantidades fraccionarias.
4. Guarda el ZIP original como respaldo; el sistema además guarda el XML de cada compra
   (botón “Ver archivo” en el detalle).

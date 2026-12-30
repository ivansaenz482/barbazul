# Etiquetas (Zebra ZD220) y Caja rápida

## 1. Imprimir etiquetas de una compra

1. Entra a **Compras** y abre la factura (o pulsa el ícono 🏷️ en la lista).
2. Pulsa **Etiquetas**.
3. Por defecto sale **una etiqueta por unidad comprada** (si entraron 10, salen 10).
4. Elige:
   - **Tamaño**: 50 × 25 mm (el más común en la Zebra ZD220), 38 × 25, 40 × 30, 32 × 25 o 100 × 50.
   - **Lista de precio**: contado, crédito o mayorista.
   - **Imprimir precio**: si el producto no tiene precio, la etiqueta sale sin valor.
   - **Modo rápido**: “Por unidad” o “1 por producto”.
5. Pulsa **Imprimir etiquetas** y confirma en el diálogo.

También puedes imprimir desde **Inventario → Etiquetas** eligiendo productos y cantidades.

## 2. Configurar la Zebra ZD220 (una sola vez)

1. Instala el driver **ZDesigner ZD220** (203 dpi).
2. En *Dispositivos e impresoras → Preferencias*:
   - Tamaño de papel: **personalizado con la medida exacta del rollo** (ej. **30 × 30 mm** o **50 × 25 mm**). Debe coincidir con el tamaño elegido en NovaSysT; si no coincide, sale una etiqueta y las de al lado en blanco o corridas.
   - Tipo de medio: **Etiquetas con espacio (gap)**.
   - Orientación: vertical.
3. En el diálogo de impresión del navegador:
   - Impresora: **Zebra ZD220**.
   - Papel: el mismo tamaño de la etiqueta.
   - Márgenes: **ninguno**.
   - Escala: **100 %** (desactiva “Ajustar a la página”).
   - Desactiva encabezados y pies de página.
4. Antes de imprimir el lote, usa **Probar calibración** en la pantalla de Etiquetas: imprime una etiqueta de prueba con el tamaño exacto. Si sale completa y centrada, la medida es correcta.
5. Si las etiquetas salen corridas o en blanco unas sí y otras no: corrige el tamaño de papel del driver (debe ser idéntico al rollo y al tamaño elegido), apaga la impresora, mantén presionado el botón de avance al encender para **calibrar** y verifica que el sensor esté en modo **gap**.

## 3. Códigos de barras

- Códigos de **13 dígitos** se imprimen como **EAN-13**.
- Códigos con letras (por ejemplo `YU281029`) se imprimen como **Code 128**.
- Si el lector no lo reconoce: usa una etiqueta más grande, revisa el contraste (impresión térmica directa se gasta con el roce) y evita códigos muy largos.

## 4. Caja rápida (POS)

- **F2**: ir al buscador.
- **F4**: cobrar.
- Escanea el código de barras y presiona **Enter** para agregarlo.
- Toca un producto de la cuadrícula para agregarlo.
- Cambia la **lista de precios** (contado / crédito / mayorista) antes de agregar.
- En el cobro: elige cliente, documento, forma de pago y usa los botones **Exacto / $5 / $10 / $20 / $50** para calcular el vuelto.
- En pantallas pequeñas aparece una barra inferior con el total y el botón **Cobrar**.

## 5. Recomendaciones

- Asigna precio de venta antes de imprimir etiquetas (los productos nuevos de una compra quedan con precio pendiente).
- Usa **50 × 25 mm** para repuestos y **100 × 50 mm** para productos con nombre largo.
- Guarda una prueba impresa de cada tamaño para calibrar la próxima vez.

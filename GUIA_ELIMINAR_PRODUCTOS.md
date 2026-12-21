# Eliminación segura de productos (sin descuadrar inventario ni historial)

## Regla principal

Un producto **nunca se borra físicamente** de la base de datos. Al pulsar **Eliminar** en Productos:

1. Si el producto tiene **stock mayor a 0** en cualquier ubicación (Local, Matriz o Sucursales), el sistema **bloquea la eliminación** y avisa cuántas unidades quedan.
   - Debes ajustar primero su stock a **0** en **Productos → Ajuste de Stock** (los productos archivados con stock también aparecen en la lista de ajuste, marcados como *archivado*).
2. Si el stock total es **0**, el producto se marca como **archivado** (`active = False`):
   - Desaparece de la lista normal de Productos y del catálogo/POS/compras nuevas.
   - Se conserva la fila del producto, por lo que **ventas, compras, movimientos de inventario, guías, conteos y kardex siguen mostrando su nombre e historial**.
   - Se puede ver en **Productos → Ver archivados** y **Reactivar** cuando se necesite.

## Qué se corrigió para que el inventario y los reportes no se descuadren

- **Reporte de inventario** (`Reportes → Inventario por categorías`, HTML y Excel): ya no excluye productos archivados que tengan stock; si tienen stock, siguen sumando unidades y valores. Se marcan con la etiqueta **Archivado**.
- **Dashboard (KPI de valor de inventario):** incluye todos los productos con stock (activos o archivados) y suma bodega Local + Matriz.
- **MEGAN (resumen de inventario):** cuenta unidades y valores incluyendo archivados con stock.
- **Ajuste de Stock:** muestra también productos archivados que aún tengan stock para poder dejarlos en 0.
- **Conteos físicos:** incluyen productos archivados que tengan stock en la ubicación a contar.
- **Editar ventas históricas:** si una venta antigua contiene un producto que luego fue archivado, al editarla el producto sigue disponible en la venta y se permite guardar sin romper el historial.
- **Editar compras históricas:** igual que ventas; los productos archivados que ya estaban en la factura siguen disponibles para esa factura.
- **Reactivar producto:** botón en **Productos → Ver archivados**; el producto vuelve a estar disponible para ventas y compras.
- **SKU duplicado:** si intentas crear un producto con el SKU de uno archivado, el mensaje indica que existe y que puedes reactivarlo.
- **Un producto archivado no se edita** hasta reactivarlo (evita agregarle stock por edición).

## Flujo recomendado para "eliminar" un producto que ya no se venderá

1. Si aún tiene stock, hacer el ajuste correspondiente a 0 (o venderlo) en **Ajuste de Stock**.
2. En **Productos**, pulsar **Eliminar** → confirmar.
3. El producto pasa a **Productos → Ver archivados**; su historial queda intacto en Kardex, compras, ventas y movimientos.

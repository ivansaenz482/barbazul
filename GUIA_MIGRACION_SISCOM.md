# Migración SISCOM → NovaSysT

Paquete de origen revisado: `D:\MIGRACION_NOVASYST_20261222` (SQLite portable en
`03_datos\datos_extraidos.sqlite`, corte 2026-12-22 ~10:30).

## Fase 1: catálogos y maestros (implementada)

Script: `herramientas/importar_siscom.py`

Importa/actualiza en NovaSysT:
- Categorías (deduplicadas por nombre)
- Proveedores
- Vendedores (con % de comisión)
- Clientes (formales + `Consumidor Final` + eventuales según opción)
- Productos: SKU, código de barras, nombre, categoría, proveedor, costo
  (`ArticuloBodega.CostoContable`), precio contado (`ArticuloPrecios` lista 1),
  precio mayorista/crédito (`Precio dos` según opción), stock local y matriz,
  stock mínimo/máximo y estado activo/inactivo.

Por defecto **no escribe nada** (modo simulación). Para aplicar en una base
local SQLite:

```powershell
# Simulación (solo lectura; guarda reporte JSON)
python herramientas\importar_siscom.py

# Aplicar en base local de prueba
python herramientas\importar_siscom.py --aplicar --database-url sqlite:///C:/ruta/local.db
```

Opciones principales:

| Opción | Valores | Default | Significado |
|---|---|---|---|
| `--clientes-eventuales` | `ninguno`, `recurrentes`, `todos` | `recurrentes` | Qué clientes eventuales importar |
| `--min-ventas-evento` | entero | `2` | Mínimo de ventas para eventuales recurrentes (además de RUC de 13 dígitos) |
| `--precio2` | `mayorista`, `credito`, `ninguno` | `mayorista` | Dónde va la lista "Precio dos" (RGN2) |
| `--stock-negativo` | `cero`, `error` | `cero` | Pasar existencias negativas a 0 o abortar |
| `--productos` | `todos`, `activos` | `todos` | Importar todos los artículos o solo activos |
| `--incluir-propietarios` | flag | desactivado | Incluir como clientes a los RUC propios (Irma/Santiago) |

## Resultado de la prueba local (opciones por defecto)

- Productos: 20.523 (16.786 activos) · Categorías únicas: 1.627
- Proveedores: 74 (1 omitido por persona inexistente)
- Vendedores: 8 (6 activos; solo Irma con 2% de comisión)
- Clientes: 2.757 (7 formales + 2.749 eventuales recurrentes/RUC + Consumidor Final)
- Stock local: 62.927 · Stock matriz: 14.212 · Total: 77.139
- Stock negativo en origen: 346 filas / -8.252 unidades → ajustadas a 0
- Valor inventario a costo: $307.564,91
- 435 productos sin costo; 6 sin "Precio dos"
- Validación de totales y stock: OK. Re-ejecutar el script es idempotente
  (actualiza existentes, no duplica).

## Decisiones pendientes antes de Fase 2 (historial)

1. Emisores SRI: SISCOM tiene dos RUC/series (`1803620234001` punto emisión
   `002`, último autorizado 32284; `0919263608001` punto emisión `002`, último
   autorizado 19178, con 10 facturas pendientes N° 19179–19189). NovaSysT hoy
   tiene una sola configuración SRI y usa `sale_id` como secuencial.
2. Stock negativo: confirmar depuración a 0 (o revisar producto por producto).
3. Historial: 95.521 ventas (2.259 anuladas), 753 compras; definir si se cargan
   en las tablas operativas o en tablas históricas separadas.
4. Ventas anuladas/inactivas y saldos: 10 ventas inactivas ($627,67), venta
   anulada con saldo $1.600, venta activa con saldo $40, NC sin cliente,
   compras inactivas con saldo $7.492,96, diferencia cheques/pagos $251,74.
5. Clientes eventuales: si se quieren todos (5.755 + formales) o solo recurrentes.
6. "Precio dos": confirmar si es mayorista, crédito u otro.

## Estado en producción

- Aplicado el **2026-12-22** con las opciones por defecto.
- Respaldo previo: `backups\produccion_pre_migracion_20261222_184627.sql` (94 KB, SHA256 en `.sha256`).
- Resultado: 1.627 categorías, 74 proveedores, 8 vendedores, 2.757 clientes y 20.523 productos
  cargados/actualizados; validación de stock y valor de inventario OK.
- El importador ahora usa inserciones en bloque (la carga completa tomó ~41 s por el proxy
  temporal de Railway, que se eliminó al terminar).
- **Historial 2026 aplicado el 2026-12-22**: 47.764 ventas (46.511 activas por
  $627.730,40; 1.250 anuladas por $26.510,92; 3 inactivas por $69,99), 80.573
  líneas de detalle y 48.384 pagos. Validación de conteos y montos contra el
  origen: OK. RUC Irma: 17.384 facturas activas ($274.463,30); RUC Santiago:
  11.024 facturas activas ($190.178,81); notas de venta activas: 18.103
  ($163.088,29). Se vincularon 45.948 ventas a clientes y 72.263 líneas a
  productos de NovaSysT. Respaldo previo:
  `backups\produccion_pre_historial_20261222.sql` (+ `.sha256`). Reporte:
  `backups\reporte_importacion_siscom_historial_2026_prod.json`. El proxy
  temporal se eliminó al terminar.
- **Historial de compras 2026 aplicado el 2026-12-22**: 389 compras
  ($389.555,43; 386 activas por $381.266,35 con saldo $40.630,50 y 3 inactivas
  por $8.289,08 con saldo $7.492,96), 5.924 líneas de detalle y 389 pagos
  ($389.555,43). Validación OK. Se vincularon 388 compras a proveedores y 5.924
  líneas a productos. Respaldo previo:
  `backups\produccion_pre_compras_20261222.sql` (+ `.sha256`). Reporte:
  `backups\reporte_importacion_siscom_compras_2026_prod.json`.

## Fase 2: historial de ventas 2026 (decidida: solo 2026, multi-RUC)

Script: `herramientas/importar_siscom_historial.py`

Decisión aplicada:
- Importar **solo las ventas de 2026** (por `Venta.Fecha`).
- Mantener el **multi-RUC**: cada factura conserva su RUC/emisor original
  (`1803620234001` Irma y `0919263608001` Santiago) y las notas de venta quedan
  como documento sin RUC.
- Cargar en **tablas históricas separadas** para no tocar las tablas operativas
  (`sales`, `sale_details`, `payments`), ni stock, caja, secuenciales SRI o
  reportes actuales:
  - `hist_ventas` (cabecera, con estado activa/anulada/inactiva y datos SRI)
  - `hist_venta_detalles` (líneas con producto, cantidad, precio y total)
  - `hist_venta_pagos` (formas de pago originales)
- Se importan las 47.764 ventas de 2026: 46.511 activas ($627.730,40),
  1.250 anuladas ($26.510,92) y 3 inactivas ($69,99). Los resúmenes y filtros
  por defecto muestran las activas; las anuladas/inactivas se conservan marcadas.
- La consulta está en el menú **Ventas → Historial de Ventas (SISCOM)** (solo
  administrador), con filtros por RUC/emisor, documento, estado, vendedor,
  fechas y búsqueda por cliente, cédula, número o clave de acceso.

Uso:

```powershell
# Simulación (solo lectura; guarda reporte JSON)
python herramientas\importar_siscom_historial.py --anio 2026

# Aplicar en base local SQLite
python herramientas\importar_siscom_historial.py --anio 2026 --aplicar --database-url sqlite:///C:/ruta/local.db
```

Es idempotente: al re-ejecutar con `--aplicar` reemplaza únicamente el año
solicitado y valida conteos y montos contra el origen. Las líneas y clientes se
vinculan a los productos/clientes de NovaSysT cuando coinciden por SKU o
identificación/nombre.

## Fase 3: historial de compras 2026 (tablas separadas)

Script: `herramientas/importar_siscom_compras_historial.py`

- Importa las compras de 2026 en tablas separadas (`hist_compras`,
  `hist_compra_detalles`, `hist_compra_pagos`) sin tocar compras, inventario ni
  pagos operativos.
- La consulta está en el menú **Inventario → Historial de Compras (SISCOM)**
  (solo administrador), con filtros por estado, fechas y búsqueda por proveedor,
  RUC, factura u observación.
- Uso: igual que el de ventas (`--anio 2026`, simulación por defecto,
  `--aplicar --database-url ...`, `--permitir-produccion` para MySQL).
- Es idempotente: reemplaza solo el año solicitado y valida conteos, montos y
  saldos contra el origen.

## Fase 4 (pendiente)

Saldos de clientes/proveedores, notas de crédito y conciliaciones históricas,
según se requiera. No ejecutar hasta definir el alcance y congelar SISCOM para
un corte definitivo.

## Cierre 2026: migración final y auditoría mes a mes

Para dejar **todo el 2026** (enero a diciembre, incluido el cierre de fin de año)
en NovaSysT:

1. Después del cierre del 31/12/2026, generar en el servidor de SISCOM un paquete
   nuevo con el mismo formato del paquete de migración, pero con la base SQLite
   exportada con la información **completa de 2026** (idealmente con las tablas
   `Venta`, `DetalleVenta`, `DetalleFormaPagoVenta`, `Compra`,
   `DetalleCompra`, `DetalleFormaPagoCompra`, además de los catálogos).
2. El importador de historial es idempotente y **reemplaza solo el año 2026**
   en las tablas históricas; se ejecuta primero en simulación y luego en
   producción (con respaldo previo obligatorio):
   ```powershell
   python herramientas\importar_siscom_historial.py --origen "D:\MIGRACION_NOVASYST_20261231\03_datos\datos_extraidos.sqlite" --anio 2026
   python herramientas\importar_siscom_compras_historial.py --origen "D:\MIGRACION_NOVASYST_20261231\03_datos\datos_extraidos.sqlite" --anio 2026
   ```
   Luego se repite con `--aplicar --permitir-produccion` usando el proxy
   temporal de la base de producción y se valida contra el origen.
   Si el paquete nuevo trae **solo el delta desde el corte anterior** (por
   ejemplo desde `2026-12-22 00:00:00`), agregar `--desde "2026-12-22 00:00:00"`
   a ambos importadores: en modo delta NO borra el resto del año ya importado,
   solo reemplaza por ID los registros incluidos en el paquete y conserva los
   anteriores. Validar siempre que `Ventas previas reemplazadas` sea coherente
   con lo que trae el paquete y que el total anual final coincida con el origen.
3. Si hubo ventas o compras registradas directamente en NovaSysT después del
   corte anterior, se conservan en las tablas operativas y la vista
   **Ventas 2026 mes a mes** las suma aparte de SISCOM (columna NovaSysT), para
   no perder información ni duplicar si SISCOM ya las incluía.
4. Para la auditoría: en **Ventas 2026 mes a mes** usar **Excel** por cada mes
   o **Auditoría total 2026 (Excel)**; en **Historial de Ventas (SISCOM)** e
   **Historial de Compras (SISCOM)** usar **Exportar Excel (filtro actual)** con
   los filtros de estado/RUC/vendedor/fechas que se necesiten.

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

## Fase 2 (pendiente)

Importación de compras, ventas, pagos, saldos y notas de crédito históricas,
con controles de suma contra el reporte de migración. No ejecutar hasta definir
las decisiones anteriores y congelar SISCOM para un corte definitivo.

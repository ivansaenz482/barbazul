# Dejar la base de datos en cero

Script: `reset_base_cero.py`

Se usa **una sola vez**, cuando ya todo esté configurado y aprobado en el SRI, y
**antes de emitir la primera factura real de producción**.

---

## Qué conserva y qué borra

| Se conserva | Se borra |
|---|---|
| Usuarios y contraseñas (`users`) | Ventas, detalles, pagos |
| Roles (`roles`) | Compras, pedidos y pagos a proveedores |
| Empresa, logo y marca (`company_settings`) | Productos, categorías, stock, movimientos |
| Configuración SRI y certificado (`sri_config`) | Clientes, proveedores, vendedores |
| | Personal, asistencia, vacaciones, adelantos, gastos |
| | Caja, guías, notas de crédito, retenciones, auditoría |

También reinicia los contadores de `sales`, `purchase_invoices`, `retenciones` y
`notas_credito`, para que la primera factura real sea **001-001-000000001**.

Esto es importante porque la clave de acceso del SRI usa el número interno de la venta
(`sale_id`). Si quedan facturas de prueba con IDs 1, 2, 3, las primeras facturas reales
saldrían con secuenciales 4, 5, 6.

---

## Antes de ejecutarlo

1. **No debe haber facturas autorizadas por el SRI en producción.** El script lo
   verifica y se detiene si las encuentra (se puede saltar con `--forzar`, pero el SRI
   rechazaría las facturas siguientes por secuencial repetido o saltado).
2. Ejecutarlo **antes** del primer comprobante real.
3. El script crea un respaldo automático antes de borrar:
   - `mysqldump` → `backups/backup_<base>_<fecha>.sql`, o
   - si no hay `mysqldump` → `backups/reset_<fecha>.json` con todas las filas.
   Si no logra respaldar, **no borra nada**.

---

## Cómo ejecutarlo

### Desde el sistema (recomendado, también sirve en Railway)

**Administración → Respaldos → "Dejar el sistema en cero"**

1. Revisa la lista de datos que se van a borrar y lo que se conserva.
2. Pulsa **Descargar respaldo completo** (archivo JSON con todas las tablas).
3. Marca la casilla, escribe `BORRAR` y confirma.

La pantalla se bloquea sola si detecta facturas autorizadas por el SRI.

### En producción (Railway, por SSH)

```bash
cd /app
/opt/venv/bin/python reset_base_cero.py
```

Escribir `BORRAR` en mayúsculas cuando lo pida.

### En local

```powershell
python reset_base_cero.py
```

### Solo ver qué borraría (sin borrar)

Ejecuta el script y escribe cualquier cosa distinta de `BORRAR`:

```powershell
python reset_base_cero.py
# ... muestra el listado de tablas y registros
> no
```

---

## Después de ejecutarlo

1. Verificar los conteos que imprime al final (usuarios y configuración en 1 o más,
   ventas y productos en 0).
2. Entrar a **NovaSysT → SRI → Configuración** y confirmar RUC, establecimiento `001`,
   punto de emisión `001`, ambiente `2 — Producción` y el certificado cargado.
3. Cargar el catálogo real de productos y clientes (o importarlo).
4. Emitir la primera factura de producción y comprobar que la clave de acceso termina
   en `000000001`.
5. A partir de ahí, **no volver a reiniciar la numeración**. El SRI exige secuenciales
   consecutivos sin saltos.

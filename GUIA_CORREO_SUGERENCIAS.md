# Correo de proveedores y sugerencia de compras

Dos ayudas para comprar mejor y con menos digitación.

---

# 1. Facturas recibidas por correo (IMAP)

**Compras → Correo de proveedores**

El sistema revisa el correo de la empresa, toma los **XML adjuntos** de los
proveedores y los deja en una bandeja para revisar. **No importa nada solo**:
tú decides qué pasa al inventario.

## Configuración (una sola vez)

En `.env` o en las variables de Railway:

| Variable | Ejemplo | Para qué |
|---|---|---|
| `IMAP_HOST` | `imap.gmail.com` | Servidor del correo |
| `IMAP_PORT` | `993` | Puerto seguro |
| `IMAP_USER` | `compras@empresa.com` | Cuenta que recibe las facturas |
| `IMAP_PASSWORD` | contraseña de aplicación | No uses la clave principal |
| `IMAP_FOLDER` | `INBOX` | Carpeta a revisar |
| `IMAP_DIAS` | `30` | Antigüedad de correos a revisar |
| `IMAP_MAX` | `40` | Máximo de correos por revisión |
| `IMAP_MARCAR_LEIDO` | `1` | Marca el correo como leído |
| `IMAP_SSL` | `1` | Conexión segura |

### Contraseña de aplicación

- **Gmail:** Cuenta → Seguridad → Verificación en 2 pasos → Contraseñas de aplicaciones.
- **Outlook / Microsoft 365:** Seguridad → Métodos de inicio de sesión avanzados → Contraseña de aplicación.
- Nunca uses la contraseña normal del correo.

## Uso

1. Pulsa **Revisar correo ahora**.
2. El resumen indica cuántos correos revisó, facturas nuevas y repetidas.
3. En la bandeja aparecen las pendientes:
   - **Revisar**: muestra proveedor, líneas y totales.
   - **Importar como compra**: elige bodega y confirma (suma stock).
   - **Ignorar**: si no corresponde.
4. También puedes **Importar todas** de una vez.

### Detalles importantes

- Se aceptan adjuntos **.xml** y **.zip**; los PDF se ignoran (para eso usa *Factura por foto*).
- **Antiduplicados** por clave de acceso: el mismo XML no se carga dos veces.
- Los correos sin XML se cuentan como “sin XML” y no se tocan.
- Si un XML está dañado o no es factura, se informa y se omite.
- La compra queda **pendiente de pago** y los productos nuevos con **precio pendiente**.

## Automatizarlo

Ejecuta `python revisar_correo.py` con un Cron Job de Railway o el Programador
de Tareas de Windows. El script revisa y guarda; tú revisas la bandeja cuando
puedas.

---

# 2. Sugerencia de compras

**Compras → Sugerencia de compras**

Calcula qué comprar según la rotación real:

```
promedio diario = unidades vendidas ÷ días del período
objetivo        = promedio diario × (cobertura + días de entrega)
comprar         = objetivo − stock actual
```

Parámetros:

- **Días de ventas**: 15, 30, 60 o 90 (histórico a analizar).
- **Cobertura**: para cuántos días quieres tener mercadería.
- **Días de entrega**: lo que tarda el proveedor en despachar.
- **Proveedor**: filtra para preparar un pedido puntual.

La tabla muestra:

- Producto, proveedor, unidades vendidas y promedio diario.
- Stock actual (en rojo si está crítico).
- **Cantidad sugerida** y costo estimado.
- Sección aparte: productos **sin ventas** pero con stock bajo.

Acciones:

- **Exportar CSV** para Excel.
- **Imprimir** para llevar al proveedor.
- Cambiar parámetros y recalcular.

## Cómo interpretarlo

- Si el producto vende 1 al día y quieres 15 días de cobertura + 7 de entrega,
  necesitas 22; si tienes 10, sugiere comprar 12.
- “Crítico” significa que el stock no alcanza para cubrir los días de entrega.
- Al inicio, con poca historia de ventas, la sugerencia será conservadora:
  revisa siempre antes de comprar.

## Límites

- Solo considera productos activos y ventas reales (no proformas).
- No conoce promociones ni estacionalidad; es una guía, no una orden.
- Ajusta la cobertura según tu capital y espacio de bodega.

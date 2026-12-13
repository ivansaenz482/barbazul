# Dinero, facturas de compra y caja

Reglas para que las facturas **cuadren al centavo** con el papel del proveedor.

---

## 1. Cómo se calcula el dinero

Todo se maneja con `Decimal` y se redondea a 2 decimales con `ROUND_HALF_UP`
(igual que una factura real). Está en `app/dinero.py`.

- Cada **línea** se redondea al centavo: `cantidad × costo unitario`.
- El **subtotal** es la suma exacta de las líneas ya redondeadas.
- El **total** es `subtotal + IVA` (o el total escrito en la factura).

Antes se usaba `float`, que genera centavos fantasma (`0.1 × 3 = 0.30000000000000004`)
y ese era uno de los motivos por los que no cuadraba.

### Montos escritos a mano

Se aceptan todas estas formas (campo de total y montos de caja):

| Escribes | Se lee como |
|---|---|
| `12,50` | 12.50 |
| `12.50` | 12.50 |
| `1.234,56` | 1234.56 |
| `1,234.56` | 1234.56 |
| `$ 1.234,56` | 1234.56 |

Regla: si hay punto y coma, el **último** es el decimal. Si hay una sola coma, es decimal
(`12,50`). Varias comas se toman como separador de miles.

---

## 2. Factura de compra (ingreso de mercadería)

Al confirmar los productos aparece el panel **Subtotal / IVA / Total**:

1. El **Subtotal** se calcula solo con las líneas.
2. Escribe el **Total de la factura**, tal como aparece impreso con IVA incluido.
3. El sistema calcula el **IVA por diferencia** y muestra el % resultante.
4. Si prefieres, deja el total vacío y usa el **% de IVA** (15 % en Ecuador).

> Si tus costos unitarios **ya incluyen IVA**, deja el IVA en `0 %`.
> Si los escribiste **sin IVA**, escribe el total de la factura (lo más seguro)
> o pon el 15 %.

Validaciones:

- El total no puede ser menor que la suma de las líneas.
- El IVA no puede ser mayor que el subtotal.
- Si el total escrito no coincide con `% × subtotal`, manda el **total escrito**
  (es el que está en el papel) y se muestra el IVA real.

El detalle de la compra muestra el desglose **Subtotal + IVA = TOTAL**, y el saldo a
pagar al proveedor se calcula sobre ese total.

### Facturas antiguas

Al actualizar, las compras que ya existían quedan con `subtotal = total` e `IVA = 0`,
así los saldos y pagos anteriores no cambian.

---

## 3. IVA en ventas: factura vs nota de venta

Los precios de venta del sistema **ya incluyen IVA**. El desglose se muestra
**solo en la factura**:

- **Factura:** Subtotal = total ÷ (1 + % IVA/100); IVA = total − subtotal; Total.
- **Nota de venta / pedido / proforma:** solo el total, sin desglose.

El porcentaje se toma de **SRI → Configuración** en el momento de emitir y se
guarda con la venta, para que no cambie si luego se modifica la tarifa.

Se muestra en:
- **Caja**, al seleccionar el documento **Factura** (subtotal, IVA y total).
- **Detalle de la venta** y su impresión.
- **Recibo de caja**.
- **RIDE del SRI** (que ya incluía el desglose).

---

## 4. Caja: apertura y cierre

**Cajas → (fecha) → Guardar caja**

- **Apertura (fondo):** si dejas el campo vacío **no se borra** el fondo ya registrado.
  Si no hay registro previo, se sugiere el **cierre del último día**.
- **Cobros efectivo:** pagos en efectivo del día (ventas y abonos posteriores).
- **Gastos de caja:** gastos en efectivo cargados a esa caja.
- **Efectivo esperado = apertura + cobros − gastos.**
- **Arqueo:** cuentas billetes y monedas y el total pasa solo al campo *Contado*.
- Al cambiar la **apertura**, el *esperado* y la diferencia del arqueo se recalculan
  en pantalla antes de guardar.
- Si el cierre **no cuadra**, exige una **nota** que justifique la diferencia
  (faltante o sobrante). La diferencia se compara al centavo exacto.

### Recomendaciones de uso

1. Abrir la caja al inicio del día con el fondo real (no dejar en 0).
2. Cargar los gastos en efectivo **a la caja correcta** (campo "Caja" del gasto);
   si no, el esperado no baja y parece faltante.
3. Al cerrar, contar primero las denominaciones y luego guardar.
4. Ventas con tarjeta o transferencia **no** entran al efectivo esperado.

---

## 5. Migración

`migrar_compras_totales.py` agrega `subtotal`, `iva_porcentaje` e `iva_amount` a
`purchase_invoices` y rellena las compras anteriores. La app también lo aplica sola
al arrancar (`app/esquema.py`), así que no hace falta ejecutarlo a mano en Railway.

# Factura de compra por foto (IA)

**Compras → Factura por foto**

Sube una foto (o PDF) de la factura del proveedor. La IA propone proveedor,
número, fecha, productos y totales. **Tú revisas y corriges** antes de guardar.
Nada se registra hasta que confirmes.

---

## 1. Requisitos

En `.env` o en las variables de Railway:

```env
AI_API_KEY=tu_clave
AI_BASE_URL=https://api.openai.com/v1
AI_MODEL_VISION=gpt-4o-mini
AI_LIMITE_FOTOS=30
```

El modelo debe **ver imágenes** (gpt-4o-mini, gpt-4o, Claude con visión, Gemini, etc.
según el proveedor compatible con OpenAI).

Sin `AI_API_KEY`, la pantalla avisa y no permite leer fotos. El resto del sistema
sigue funcionando (usa XML del SRI o ingreso manual).

---

## 2. Cómo se usa

1. **Compras → Factura por foto**.
2. Elige la bodega destino y sube la foto (JPG/PNG/WEBP) o el PDF.
3. La IA devuelve una **vista previa editable**:
   - Proveedor y RUC (se crea si no existe).
   - Número y fecha de la factura.
   - Productos con cantidad y costo unitario.
   - Subtotal, IVA y total.
4. Corrige lo que esté mal:
   - Agrega o quita líneas.
   - Ajusta cantidades y costos.
   - Ajusta el total para que coincida con el papel.
5. **Guardar compra**: se suma el stock y se crean los productos nuevos
   (con precio de venta pendiente). Luego puedes imprimir etiquetas.

---

## 3. Cómo interpreta los datos

- La IA devuelve un **nivel de confianza** (alta/media/baja) y notas.
- Si detecta que los precios **ya incluyen IVA**, los convierte a costo sin IVA
  y avisa en pantalla. Revisa que el total siga coincidiendo con el papel.
- El **subtotal se recalcula** con las líneas que dejes; el IVA sale del % que
  indiques; el total es el que confirmes (por eso puedes ajustarlo al papel).
- Si el número de factura ya existe para ese proveedor, **no deja duplicar**.

---

## 4. Costos y límites

- Cada lectura consume tokens de visión: aproximadamente **$0.005–0.02 por foto**
  según el modelo.
- Límite diario: `AI_LIMITE_FOTOS` (30 por defecto).
- Cada lectura queda en **Auditoría** (`ia_foto`).

---

## 5. Privacidad

- La imagen se envía al proveedor de IA para su lectura.
- El archivo queda guardado en la compra (botón “Ver archivo” del detalle).
- No se envían certificados, claves ni datos de clientes.
- Avisa en el contrato que se usa un proveedor de IA para leer facturas.

---

## 6. Consejos para una buena lectura

- Foto completa, derecha y con buena luz.
- Una factura por imagen.
- Que se lean RUC, número, fecha y total.
- Si el proveedor envía **XML**, úsalo: es 100 % exacto y sin costo de IA.
- La IA puede equivocarse: **siempre revisa** antes de guardar.

---

## 7. Problemas comunes

| Problema | Solución |
|---|---|
| “Falta configurar AI_API_KEY” | Agrega la variable y reinicia el servicio |
| No detecta productos | Foto más clara, completa y derecha |
| Total no coincide | Ajusta líneas o escribe el total del papel |
| Precios con IVA | Revisa el aviso y los costos convertidos |
| Límite alcanzado | Espera al día siguiente o sube `AI_LIMITE_FOTOS` |

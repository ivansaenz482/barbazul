# MEGAN — Asistente de NovaSysT

Botón flotante **“MEGAN”** (globo de colores, esquina inferior derecha), solo para el administrador.
Responde con **datos reales** del sistema: ventas, stock, clientes, compras, gastos y caja.

La IA es de **solo lectura**: no factura, no borra ni modifica nada.
Puedes preguntarle **por texto** desde el panel.

---

## 1. Dos modos

| Modo | Cuándo | Qué usa | Costo |
|---|---|---|---|
| **Local** (por defecto) | Sin `AI_API_KEY` | Reglas internas + tus datos | $0 |
| **IA conectada** | Con `AI_API_KEY` | Modelo compatible con OpenAI + herramientas | Según consumo |

El modo local entiende preguntas típicas:

- ¿Cuánto vendí hoy / ayer / este mes?
- ¿Qué productos están por agotarse?
- ¿Quién me debe más?
- ¿Cuánto debo a proveedores?
- ¿Cómo va la caja de hoy?
- ¿Cuáles son los productos más vendidos?
- ¿Cuánto gasté en el mes?
- ¿Cuántos productos y cuánto vale el inventario?
- **¿Cuánto cuesta el filtro X?** / **¿tiene stock del código Y?** (busca en tu catálogo)
- ¿Cómo te llamas? / gracias

Si la pregunta no coincide, muestra ejemplos de lo que sí puede responder.
Cada respuesta tiene un enlace **“Enseñar”** para guardar la respuesta correcta sin salir del chat.

---

## 2. Entrada por texto

- Escribe la pregunta en el panel y pulsa enviar (o Enter).
- Atajos: **F2** vuelve al buscador de la caja; dentro de MEGAN solo se usa el texto.
- El micrófono se retiró para evitar problemas de permisos del navegador.
- **El globo de MEGAN se puede arrastrar**: tómalo y muévelo a otra esquina si estorba.
  La posición se recuerda en ese navegador.

---

## 3. Aprendizaje (retroalimentación)

MEGAN mejora con el uso:

1. **Calificación:** cada respuesta tiene 👍 / 👎. Lo que marcas como útil se usa como
   ejemplo para las próximas consultas cuando la IA está conectada.
2. **Enseñar respuestas:** **Administración → MEGAN (aprendizaje)**.
   - Escribe una pregunta y la respuesta exacta que debe dar.
   - Cuando alguien haga una pregunta similar, MEGAN responde eso **sin gastar IA**.
   - Puedes editar, desactivar o eliminar lo enseñado.
3. **Preguntas frecuentes:** la pantalla muestra lo que más preguntan (con un botón
   para enseñar la respuesta) y las respuestas marcadas como **no útiles** para corregirlas.
4. **Estadísticas:** preguntas recibidas, útiles, no útiles y respuestas enseñadas.
5. **Paquete inicial:** el botón **“Cargar respuestas sugeridas”** agrega respuestas sobre
   el uso del sistema y los datos de la empresa. No duplica las que ya existen.
   Las políticas de horario, garantía, envíos y devoluciones quedan marcadas como
   **“Por confirmar”** para que las edites con la información real.

Así MEGAN “aprende del caso”: primero busca una respuesta aprobada por el negocio;
si no existe, usa la IA o las reglas locales.

---

## 4. Activar la IA real

En el archivo `.env` (local) o en **Variables** de Railway:

```env
AI_API_KEY=tu_clave
AI_BASE_URL=https://api.openai.com/v1
AI_MODEL=gpt-4o-mini
AI_MAX_TOKENS=700
AI_LIMITE_DIARIO=60
```

Ejemplos de proveedores:

| Proveedor | `AI_BASE_URL` | `AI_MODEL` |
|---|---|---|
| OpenAI | `https://api.openai.com/v1` | `gpt-4o-mini` |
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat` |
| Groq | `https://api.groq.com/openai/v1` | `llama-3.3-70b-versatile` |

La clave **nunca** va en el navegador ni en el repositorio: solo en variables de entorno.
Al guardar la variable, reinicia el servicio.

---

## 5. Costos aproximados

Con `gpt-4o-mini` y respuestas cortas:

- 300 consultas al mes ≈ **$1–5**
- 1.000 consultas al mes ≈ **$5–15**

El límite diario (`AI_LIMITE_DIARIO`, 60 por usuario) evita sorpresas. Cada consulta
queda registrada en **Auditoría** y en el historial de MEGAN.

---

## 6. Qué datos se envían

Solo **resultados agregados** que producen las herramientas internas:

- Totales de ventas, costos y utilidad.
- Nombres de productos y stock (no datos de clientes).
- Saldos por cliente **solo si preguntas por deudas** (nombre y monto).
- Compras pendientes por proveedor.
- Totales de caja y gastos.

No se envían cédulas, teléfonos, correos, certificados ni respaldos.

---

## 7. Privacidad y responsabilidad

- Avisa en el contrato que el sistema puede usar un proveedor de IA para consultas.
- La IA no reemplaza la facturación electrónica ni la validación del SRI.
- Si el proveedor de IA falla, MEGAN responde en **modo local** automáticamente.
- Puedes desactivar la IA borrando `AI_API_KEY`; MEGAN sigue funcionando en modo local.

---

## 8. Ideas para la siguiente fase

1. **Facturas por foto**: la IA extrae proveedor y líneas, tú confirmas.
2. **Sugerencia de compras** por rotación y estacionalidad.
3. **Alertas inteligentes**: diferencias de caja, precios raros, clientes que se atrasan.
4. **Mensajes de cobro** redactados según el cliente y los días vencidos.

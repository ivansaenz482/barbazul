# Micrófono de MEGAN

MEGAN puede escuchar tus preguntas usando el **reconocimiento de voz del navegador**.
No se guarda el audio: solo se convierte en texto y se envía como pregunta.

---

## 1. Requisitos

| Requisito | Detalle |
|---|---|
| Navegador | **Chrome o Edge** (Firefox no soporta reconocimiento de voz) |
| Conexión | El reconocimiento de Chrome usa internet |
| Dirección | **https://** o **http://localhost**. En una IP http (ej. `192.168.1.10:5010`) el navegador bloquea el micrófono |
| Permiso | Micrófono permitido para el sitio |
| Dispositivo | Micrófono conectado y configurado en Windows/Android |

> En producción usa **https://novasyst-production.up.railway.app**. En la computadora
> de desarrollo usa **http://localhost:5010** (no la IP de red).

---

## 2. Activar el permiso (Chrome / Edge en Windows)

1. Abre el sistema.
2. Toca el **candado** 🔒 (o el ícono de ajustes) a la izquierda de la dirección.
3. Entra a **Permisos del sitio** (o *Configuración del sitio*).
4. En **Micrófono**, elige **Permitir**.
5. **Recarga** la página con F5.
6. Pulsa el micrófono de MEGAN y habla.

Si no aparece el aviso, revisa:

- **Windows → Configuración → Privacidad y seguridad → Micrófono**:
  activa “Permitir que las aplicaciones accedan al micrófono” y permite Chrome/Edge.
- **Sonido de Windows**: que el micrófono correcto esté seleccionado como dispositivo de entrada.

También puedes revisar `chrome://settings/content/microphone` y quitar el bloqueo
del sitio.

---

## 3. Android (Chrome)

1. Abre el sitio.
2. Toca el **candado** en la barra de direcciones.
3. **Permisos → Micrófono → Permitir**.
4. Si no aparece, ve a **Ajustes del teléfono → Aplicaciones → Chrome → Permisos → Micrófono**.

---

## 4. App instalada (PWA)

La app instalada usa los mismos permisos del sitio:

1. Abre la app.
2. Toca el candado o revisa los permisos de la app en el sistema.
3. Permite el micrófono y vuelve a abrir MEGAN.

Si sigue bloqueado, desinstala la app, borra los datos del sitio y vuelve a instalarla.

---

## 5. Mensajes que puede mostrar MEGAN

| Mensaje | Qué hacer |
|---|---|
| “El navegador bloqueó el micrófono” | Permitir en el candado y recargar |
| “El micrófono solo funciona con HTTPS o localhost” | Cambiar a https:// o localhost |
| “No se encontró un micrófono” | Conectar/configurar el micrófono |
| “El reconocimiento de voz necesita internet” | Revisar conexión |
| “No escuché nada” | Acercarse y repetir |

El panel de MEGAN incluye el enlace **“¿No funciona el micrófono?”** con estos pasos.

---

## 6. Privacidad

- La transcripción la hace el navegador (Chrome puede usar servicios de Google).
- El audio **no se almacena** en NovaSysT.
- Solo se guarda la pregunta en texto (para el aprendizaje y las estadísticas).
- Si prefieres no usar voz, escribe la pregunta normalmente.

---

## 7. Si nada funciona

- Prueba otro navegador (Chrome/Edge).
- Prueba con `https://` o `localhost`.
- Revisa que el micrófono funcione en otra aplicación (por ejemplo, una videollamada).
- Como respaldo, escribe la pregunta: MEGAN responde igual.

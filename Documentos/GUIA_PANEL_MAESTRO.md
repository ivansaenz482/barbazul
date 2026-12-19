# Guía del Panel Maestro NovaSysT

El **Panel Maestro** es la aplicación separada con la que administras a todos tus clientes de NovaSysT desde `novasystec.pro`.

- Código del panel: `C:\Users\leo-p\OneDrive\Escritorio\novasyst-panel` (repositorio Git propio).
- Documentación completa del panel: `README.md` dentro de esa carpeta.
- Este documento resume la integración con el sistema de cada cliente.

## 1. Qué permite

- Ver todos los clientes, su plan ($32 mensual / $335 anual), precio, próximo pago y estado.
- Registrar pagos y actualizar automáticamente el próximo vencimiento.
- Ver clientes vencidos, por vencer y sistemas sin conexión.
- Consultar métricas en vivo de cada sistema: usuarios activos, ventas del mes, facturas/notas, stock bajo, último acceso, certificado SRI (vencimiento y ambiente), último respaldo y latencia.
- Guardar historial de pagos y métricas por cliente.
- Administrar la cuenta del propietario del panel.

## 2. Endpoint de métricas agregado al sistema de clientes

Se agregó al sistema NovaSysT:

- `app/routes/metricas.py` → ruta `GET /api/metricas` (solo lectura de métricas).
- `app/routes/control.py` → rutas `GET/POST /api/control` (control remoto) y `/licencia` (aviso de suspensión).
- `app/licencia.py` → filtro que aplica el estado de licencia (`activo`, `solo_lectura`, `suspendido`).
- `app/esquema.py` → agrega automáticamente las columnas `licencia_estado`, `licencia_mensaje` y `licencia_actualizada_en` en `company_settings`.
- `app/config.py` → variables `METRICAS_TOKEN`, `CONTROL_TOKEN` y `APP_VERSION`.
- `.env.example` → documentación de las variables.

## Control remoto del sistema (Fase 2)

Cada cliente tiene en el panel un **token de control** (se genera automático; visible en su ficha). En el sistema del cliente se configura:

```
CONTROL_TOKEN = <token de control del cliente>
```

Desde la ficha del cliente en el panel, la tarjeta **Control del sistema** permite:

| Botón | Estado | Efecto en el sistema del cliente |
|---|---|---|
| **Reactivar** | `activo` | Operación normal |
| **Solo lectura** | `solo_lectura` | Consultar/exportar sí; bloquea guardar cambios y nuevas ventas (banner amarillo) |
| **Suspender** | `suspendido` | Bloquea todo y muestra pantalla "Sistema suspendido" con el mensaje; no borra datos |

- `GET /api/control` con `X-Control-Token` devuelve el estado actual; `POST /api/control` cambia el estado (`{"estado":"solo_lectura","mensaje":"..."}`).
- `/api/control` responde `503` si `CONTROL_TOKEN` está vacío y `401` si el token es incorrecto.
- En estado `suspendido` siguen permitidos `/login`, `/logout`, `/licencia`, `/api/metricas` y `/api/control`; el resto se bloquea.
- Todo cambio queda en `audit_logs` con usuario `Panel Maestro` y en la actividad del panel.
- La suspensión automática por vencimiento aún no se ejecuta; el control es manual.

Seguridad del endpoint:

| Caso | Respuesta |
|---|---|
| `METRICAS_TOKEN` vacío en el sistema del cliente | `503` (deshabilitado) |
| Token ausente o incorrecto | `401` |
| Token correcto (`X-Metricas-Token` o `Authorization: Bearer ...`) | `200` con JSON de métricas |

## 3. Activar métricas en un cliente

1. Después de desplegar el sistema de cada cliente con este cambio, en el panel crea/edita el cliente con:
   - **URL del sistema**: `https://esmotorparts.novasystec.pro`
   - **Token de métricas**: se genera solo al crear el cliente; se muestra en su ficha.
2. En Railway, en el servicio de ese cliente, agrega la variable:
   ```
   METRICAS_TOKEN = <token de la ficha del cliente>
   ```
3. Railway redespliega automáticamente. Prueba:
   ```powershell
   curl.exe -s https://esmotorparts.novasystec.pro/api/metricas -H "X-Metricas-Token: TOKEN"
   ```
4. En el panel: ficha del cliente → **Sincronizar ahora**, o **Métricas → Sincronizar todos**.

## 4. Despliegue del panel

El panel es un proyecto Flask independiente con su propio MySQL y su propio servicio Railway. Pasos completos en `novasyst-panel/README.md`. En resumen:

1. Subir `novasyst-panel` a un repositorio GitHub nuevo.
2. En Railway: nuevo proyecto → servicio web desde ese repo + MySQL.
3. Variables: `SECRET_KEY`, `DATABASE_URL=${{ MySQL.MYSQL_PRIVATE_URL }}`, `BEHIND_PROXY=1`.
4. Custom Domain `novasystec.pro` (puerto 8080) y en Porkbun editar el **ALIAS** raíz al target de Railway + agregar el TXT de verificación.
5. Entrar a `/setup`, crear el administrador y empezar a usar el panel.

> Importante: antes de apuntar `novasystec.pro` al panel, confirmar que el dominio ya resuelve sin error DNSSEC (en Porkbun: REGISTRO DNSSEC en 0 records y PORKBUN DNSSEC en OFF).

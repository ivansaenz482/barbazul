# NovaSysT · Panel Maestro

Panel de administración empresarial para controlar todos los sistemas NovaSysT de tus clientes desde un solo lugar: clientes, planes, pagos, vencimientos, métricas en vivo y estado de cada instalación.

> Proyecto independiente del sistema de facturación de cada cliente. Tiene su propia base de datos y su propio despliegue. Dominio principal: **novasystec.pro**.

## Funcionalidades (Fase 1)

- Login seguro con contraseña cifrada (scrypt) y CSRF en todos los formularios.
- Configuración inicial guiada: la primera vez que se abre el panel se crea la cuenta de administrador en `/setup` y luego esa ruta queda bloqueada.
- **Dashboard ejecutivo**: MRR, ingresos del mes, clientes, sistemas en línea, gráfica de ingresos de 6 meses, distribución por plan, alertas de cobro y actividad reciente.
- **Clientes**: alta/edición, plan mensual ($32), anual ($335) o personalizado, precio, fechas de inicio y próximo pago, estado (activo, prueba, suspendido, cancelado), URL del sistema, token de métricas y notas internas.
- **Pagos**: registro por cliente o desde la sección Pagos; extiende automáticamente el próximo vencimiento según el plan y guarda historial con referencia y método.
- **Métricas**: consulta `GET /api/metricas` de cada sistema, guarda historial y muestra usuarios activos, ventas del mes, facturas/notas, stock bajo, último acceso, vencimiento del certificado SRI, ambiente SRI, último respaldo y latencia.
- **Estado del sistema por cliente**: En línea / Sin conexión / Desactualizado / Sin datos.
- **Bitácora** de acciones del administrador.

## Tecnología

- Python 3.12 · Flask 3 · Flask-SQLAlchemy · Flask-Login · Flask-WTF (CSRF)
- SQLite en local (cero configuración) / MySQL en producción (Railway)
- Interfaz propia responsive con CSS moderno, Chart.js local (sin CDN para las gráficas tras el primer render) e iconos SVG inline.
- Gunicorn para producción.

## Estructura

```
novasyst-panel/
  app/
    __init__.py            # app factory, filtros, manejo de errores
    config.py              # variables de entorno
    extensions.py          # db, login_manager, csrf
    models/models.py       # Admin, Cliente, Pago, Metrica, Actividad
    routes/                # auth, dashboard, clients, payments, metrics, settings
    services/panel.py      # lógica de pagos, periodos, sincronización de métricas
    templates/             # plantillas Jinja
    static/css/panel.css   # estilos
    static/js/panel.js     # interacciones y gráficas
    static/js/chart.umd.min.js
    static/img/logo_novasyst_square.png
  run.py                   # servidor local de desarrollo
  wsgi.py                  # entrada para Gunicorn / Railway
  seed_demo.py             # datos de ejemplo SOLO para pruebas locales
  Procfile / railway.json  # despliegue Railway
  requirements.txt
  .env.example
```

## Probar en local

```powershell
cd C:\Users\leo-p\OneDrive\Escritorio\novasyst-panel
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
python run.py
```

Abre `http://127.0.0.1:5050`. Como no existe administrador, entra a `/setup` y crea tu cuenta. Luego inicia sesión y empieza a registrar clientes.

### Datos de demostración (opcional, solo local)

```powershell
$env:DEMO_SEED="1"
$env:DATABASE_URL="sqlite:///C:/Users/leo-p/AppData/Local/Temp/panel_demo.db"
$env:DEMO_ADMIN_EMAIL="admin@novasystec.pro"
$env:DEMO_ADMIN_PASSWORD="UnaClaveLarga123"
python seed_demo.py
python run.py
```

> `seed_demo.py` se niega a ejecutarse si `DEMO_SEED` no es `1`. No lo uses contra la base de producción.

## Desplegar en Railway (recomendado)

El panel ya está publicado como la rama **`panel-maestro`** dentro del repositorio `ivansaenz482/barbazul` (rama independiente, no afecta la rama `main` del sistema de clientes).

1. En Railway: crea un **proyecto nuevo** (o un servicio nuevo dentro del proyecto actual) → **Deploy from GitHub repo** → elige `ivansaenz482/barbazul`.
2. En el servicio del panel, cambia la rama de origen: **Settings → Source → Branch → `panel-maestro`** (o selecciónala al crear el servicio). El código del panel queda en la raíz de esa rama, por lo que Railway usa directamente su `Procfile`/`railway.json`.
3. Agrega una base de datos MySQL: **+ New → Database → MySQL** (o reutiliza la MySQL existente creando una base separada `panel_novasyst` y su usuario).
4. En las **Variables** del servicio web del panel configura:
   - `SECRET_KEY`: una cadena larga y aleatoria (por ejemplo salida de `python -c "import secrets; print(secrets.token_urlsafe(48))"`).
   - `DATABASE_URL`: referencia a la URL privada de tu MySQL, por ejemplo `${{ MySQL.MYSQL_PRIVATE_URL }}` (ajusta el nombre del servicio de base de datos).
   - `BEHIND_PROXY=1`
   - `APP_NAME=NovaSysT Panel Maestro`
   - `APP_VERSION=2026.12`
5. Railway usará `Procfile`/`railway.json` (Gunicorn) y verificará `/login`.
6. Entra a la URL de Railway, abre `/setup`, crea tu administrador y guarda bien las credenciales.
7. **Dominio `novasystec.pro`**:
   - En Railway: servicio del panel → **Settings → Networking → + Custom Domain** → escribe `novasystec.pro` y selecciona el puerto **8080**.
   - Copia el **CNAME target** y el **TXT de verificación** que mostrará Railway.
   - En **Porkbun → Domain Management → novasystec.pro → DNS Records**: edita el registro **ALIAS** del dominio raíz (`novasystec.pro`) para que apunte al target de Railway (Porkbun soporta ALIAS/CNAME flattening) y agrega el **TXT** de verificación con el host que indique Railway. No borres los CNAME de los subdominios de clientes.
   - Espera la verificación y el certificado HTTPS automático.
   - Opcional: agrega también `www.novasystec.pro` como segundo dominio personalizado o usa **URL Forwarding** en Porkbun hacia `https://novasystec.pro`.
8. Conecta las métricas de cada cliente (ver abajo).

### Nota sobre el dominio y DNSSEC

Antes de conectar el dominio raíz, confirma que `novasystec.pro` resuelva sin errores DNSSEC:

```powershell
nslookup -type=NS novasystec.pro 8.8.8.8
```

Si devuelve `Server failed` o un error de validación DNSSEC, revisa en Porkbun que **REGISTRO DNSSEC** esté en **0 records** y **PORKBUN DNSSEC** en **OFF**. Los cambios de DS pueden tardar hasta una hora (o más) en propagarse.

## Conectar las métricas de cada cliente

Cada instalación del sistema NovaSysT (el de cada cliente) expone `GET /api/metricas`.

1. En el panel, crea el cliente o edítalo: la URL del sistema es la de su instalación (ej. `https://esmotorparts.novasystec.pro`) y el **token de métricas** se genera automáticamente al crear el cliente (puedes verlo, copiarlo o regenerarlo en su ficha).
2. En el servicio Railway de ese cliente, agrega la variable de entorno:
   ```
   METRICAS_TOKEN=<el token de la ficha del cliente>
   ```
3. Reinicia/despliega el servicio del cliente.
4. Prueba desde tu PC:
   ```powershell
   curl.exe -s https://esmotorparts.novasystec.pro/api/metricas -H "X-Metricas-Token: TOKEN_DEL_CLIENTE"
   ```
   Debe responder JSON con `"estado": "ok"`.
5. En la ficha del cliente (o en **Métricas → Sincronizar todos**) pulsa **Sincronizar ahora**. Verás el estado y las métricas en el panel.

Campos que devuelve el endpoint del cliente:

```json
{
  "estado": "ok",
  "version": "2026.12",
  "empresa": {"nombre": "...", "nombre_comercial": "...", "ruc": "..."},
  "usuarios_activos": 3,
  "ventas_mes": 1250.50,
  "facturas_mes": 42,
  "notas_venta_mes": 18,
  "productos_total": 412,
  "productos_stock_bajo": 4,
  "ultimo_acceso": "2026-12-17T10:30:00",
  "sri_configurado": true,
  "sri_ambiente": "Pruebas",
  "certificado_sri_vence": "2028-05-10",
  "certificado_estado": "vigente",
  "ultimo_respaldo": "2026-12-16"
}
```

- Si `METRICAS_TOKEN` no está configurado en el cliente, el endpoint responde `503`.
- Si el token no coincide, responde `401`.
- El panel no guarda contraseñas de los sistemas de clientes; solo el token de lectura de métricas.

## Seguridad recomendada

- Usa una contraseña única y larga para el administrador del panel; actívala solo para ti.
- Nunca compartas tu contraseña de Porkbun, Railway ni del panel. Para delegar Railway usa **Members** en lugar de compartir credenciales.
- `SECRET_KEY` distinto en el panel y en cada cliente; `BEHIND_PROXY=1` en producción.
- Base de datos del panel separada de las bases de los clientes.
- Revisa los registros de acceso de Railway y mantén respaldos de la base del panel.
- El panel es la Fase 1: gestión de clientes, pagos, estados y métricas de lectura. Las acciones remotas sobre los sistemas de clientes (suspensión automática, backups remotos, actualizaciones) se pueden agregar como Fase 2 con endpoints firmados.

## Próximos pasos sugeridos (Fase 2)

1. Sincronización automática programada (cron/scheduler diario) y alertas por correo de próximos vencimientos o sistemas caídos.
2. Acciones remotas autorizadas: modo mantenimiento, respaldo remoto y bloqueo por falta de pago mediante un token de administración distinto al de lectura.
3. Página pública/landing en `novasystec.pro` y portal para clientes.
4. Roles y permisos dentro del panel (por ejemplo, un usuario de soporte con permisos limitados).
5. Historial de auditoría exportable y reportes de ingresos por periodo.

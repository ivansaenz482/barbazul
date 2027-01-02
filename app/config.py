import os
from datetime import timedelta
from dotenv import load_dotenv

load_dotenv()


class Config:
    """Configuracion base leida desde variables de entorno (.env)"""

    SECRET_KEY = os.getenv("SECRET_KEY", "dev-key-cambiar")
    # Clave opcional para cifrar las plantillas de huella. Si esta vacia se deriva de SECRET_KEY.
    BIOMETRIC_KEY = os.getenv("BIOMETRIC_KEY", "").strip()

    # Puerto del servidor web (se cambio de 5000 a 5010 para no chocar con el
    # sistema de la copia. Se puede cambiar desde .env -> PORT)
    PORT = int(os.getenv("PORT", "5010"))

    DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
    DB_PORT = os.getenv("DB_PORT", "3306")
    DB_USER = os.getenv("DB_USER", "root")
    DB_PASSWORD = os.getenv("DB_PASSWORD", "")
    DB_NAME = os.getenv("DB_NAME", "sistema_inventario_huang")

    # Si existe DATABASE_URL (Railway, Render, Aiven, PlanetScale...) se usa esa.
    # Si no, se arma la cadena con las variables DB_* de arriba.
    _database_url = os.getenv("DATABASE_URL", "").strip()
    if _database_url:
        if _database_url.startswith("mysql://"):
            _database_url = _database_url.replace("mysql://", "mysql+pymysql://", 1)
        SQLALCHEMY_DATABASE_URI = _database_url
    else:
        SQLALCHEMY_DATABASE_URI = (
            f"mysql+pymysql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
        )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Poner en 1 cuando el sistema corre detras de un proxy con HTTPS (Nginx/Railway).
    BEHIND_PROXY = os.getenv("BEHIND_PROXY", "0") == "1"

    # ---- Seguridad de la sesion / cookies ----
    # La cookie de sesion no es accesible por JavaScript y viaja cifrada en HTTPS.
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    # Solo marcar Secure cuando hay HTTPS (en local por http://127.0.0.1 no debe ir Secure).
    SESSION_COOKIE_SECURE = BEHIND_PROXY
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
    SESSION_REFRESH_EACH_REQUEST = True
    # Tamano maximo de subida de archivos (16 MB)
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024

    # Zona horaria del negocio (horas respecto a UTC). Ecuador = -5 (sin horario de verano).
    TIMEZONE_OFFSET = int(os.getenv("TIMEZONE_OFFSET", "-5"))

    # URL publica del sistema (para generar QR que funcionen desde el celular).
    # Ej: https://novasyst-production.up.railway.app
    PUBLIC_URL = os.getenv("PUBLIC_URL", "").strip()

    # Asistente IA (opcional). Sin AI_API_KEY funciona en modo local (reglas).
    AI_API_KEY = os.getenv("AI_API_KEY", "").strip()
    AI_BASE_URL = os.getenv("AI_BASE_URL", "https://api.openai.com/v1").strip() or "https://api.openai.com/v1"
    AI_MODEL = os.getenv("AI_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"
    AI_MAX_TOKENS = int(os.getenv("AI_MAX_TOKENS", "700"))
    AI_LIMITE_DIARIO = int(os.getenv("AI_LIMITE_DIARIO", "60"))
    AI_MODEL_VISION = os.getenv("AI_MODEL_VISION", os.getenv("AI_MODEL", "gpt-4o-mini")).strip() or "gpt-4o-mini"
    AI_LIMITE_FOTOS = int(os.getenv("AI_LIMITE_FOTOS", "30"))

    # Correo IMAP para recibir los XML de los proveedores (opcional).
    IMAP_HOST = os.getenv("IMAP_HOST", "").strip()
    IMAP_PORT = int(os.getenv("IMAP_PORT", "993"))
    IMAP_USER = os.getenv("IMAP_USER", "").strip()
    IMAP_PASSWORD = os.getenv("IMAP_PASSWORD", "").strip()
    IMAP_FOLDER = os.getenv("IMAP_FOLDER", "INBOX").strip() or "INBOX"
    IMAP_SSL = os.getenv("IMAP_SSL", "1") != "0"
    IMAP_DIAS = int(os.getenv("IMAP_DIAS", "30"))
    IMAP_MAX = int(os.getenv("IMAP_MAX", "40"))
    IMAP_MARCAR_LEIDO = os.getenv("IMAP_MARCAR_LEIDO", "1") != "0"

    # Token para el endpoint /api/metricas que consulta el Panel Maestro.
    # Si se deja vacio, el endpoint responde 503 (deshabilitado).
    METRICAS_TOKEN = os.getenv("METRICAS_TOKEN", "").strip()

    # Token para el endpoint /api/control (suspender / solo lectura / reactivar)
    # que usa el Panel Maestro. Si esta vacio, el control remoto queda deshabilitado.
    CONTROL_TOKEN = os.getenv("CONTROL_TOKEN", "").strip()

    # Version visible en el Panel Maestro (opcional)
    APP_VERSION = os.getenv("APP_VERSION", "2026.12").strip() or "2026.12"

    # Datos de la empresa emisora. Se usan como valores por defecto en los
    # comprobantes y reportes; si existe configuracion SRI, esa tiene prioridad.
    EMPRESA_NOMBRE = os.getenv("EMPRESA_NOMBRE", "SALINAS ESCOBAR IRMA LILIANA")
    EMPRESA_NOMBRE_COMERCIAL = os.getenv("EMPRESA_NOMBRE_COMERCIAL", "E&S MOTOR PART'S")
    EMPRESA_RUC = os.getenv("EMPRESA_RUC", "1803620234001")
    EMPRESA_DIRECCION = os.getenv("EMPRESA_DIRECCION", "CCOP. FICOA DE MONTALVO SOLAR 3 Y SN, PASCUALES, GUAYAQUIL, GUAYAS")
    EMPRESA_TELEFONO = os.getenv("EMPRESA_TELEFONO", "0999465162")
    EMPRESA_EMAIL = os.getenv("EMPRESA_EMAIL", "")
    EMPRESA_CIUDAD = os.getenv("EMPRESA_CIUDAD", "Guayaquil, Ecuador")

    # Notificaciones push (Web Push / VAPID). Se pueden sobreescribir por .env.
    VAPID_PUBLIC_KEY = os.getenv("VAPID_PUBLIC_KEY",
                                 "BJdJrzsAp3V4gsj-gkgaGVtJdUqYrfE88IMDOvU8h1GM9UGkyzH9sI4oXv0BC8Fteu68Ed64kEWANA6B86RIZxY")
    VAPID_PRIVATE_KEY = os.getenv("VAPID_PRIVATE_KEY",
                                  "MIGHAgEAMBMGByqGSM49AgEGCCqGSM49AwEHBG0wawIBAQQgZrKqZf8e_RwyghpZYtp6qplvo1EpGHPpxVFfFm-JSDahRANCAASXSa87AKd1eILI_oJIGhlbSXVKmK3xPPCDAzr1PIdRjPVBpMsx_bCOKF79AQvBbXruvBHeuJBFgDQOgfOkSGcW")
    VAPID_SUBJECT = os.getenv("VAPID_SUBJECT", "mailto:admin@barbazul.local")

    # Carpeta donde se guardan las facturas (PDF/imagen) subidas
    UPLOAD_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "uploads", "facturas")
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024  # 16 MB max por archivo
    ALLOWED_EXTENSIONS = {"pdf", "png", "jpg", "jpeg"}

    # Ruta al ejecutable de Tesseract OCR (opcional, solo si no esta en el PATH del sistema)
    TESSERACT_CMD = os.getenv("TESSERACT_CMD", "").strip()

    # API opcional para consultar cedula/RUC (Ecuador). Si se deja vacio, solo se
    # valida localmente (algoritmo modulo 10).
    #   CEDULA_API_URL=https://mi-api.com/consulta/{cedula}   (usa {cedula} o {ruc})
    #   CEDULA_API_TOKEN=mi_token           (opcional; se envia como cabecera)
    #   CEDULA_API_HEADER=Authorization     (nombre de la cabecera del token)
    CEDULA_API_URL = os.getenv("CEDULA_API_URL", "").strip()
    CEDULA_API_TOKEN = os.getenv("CEDULA_API_TOKEN", "").strip()
    CEDULA_API_HEADER = os.getenv("CEDULA_API_HEADER", "Authorization").strip()

    # Correo de alertas (opcional). Si se deja vacio, el sistema simplemente no envia correos.
    SMTP_HOST = os.getenv("SMTP_HOST", "")
    SMTP_PORT = os.getenv("SMTP_PORT", "587")
    SMTP_USER = os.getenv("SMTP_USER", "")
    SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
    ALERT_EMAIL_TO = os.getenv("ALERT_EMAIL_TO", "")

    # Respaldo automatico de la base de datos
    BACKUP_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backups")
    MYSQLDUMP_PATH = os.getenv("MYSQLDUMP_PATH", "").strip()
    MAX_BACKUPS = os.getenv("MAX_BACKUPS", "30")

    # Entorno de DEMO (pruebas). Si es "1", muestra un aviso claro de que es
    # un entorno de pruebas y NO el sistema real del negocio.
    DEMO_MODE = os.getenv("DEMO_MODE", "0") == "1"

    # Fotos de perfil de usuario
    AVATAR_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "uploads", "avatars")
    ALLOWED_AVATAR_EXTENSIONS = {"png", "jpg", "jpeg"}

    # Imagenes de productos
    PRODUCT_IMAGE_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "uploads", "productos")
    ALLOWED_PRODUCT_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}

    # Logo del negocio (aparece en facturas/notas de venta y en el menu)
    LOGO_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "uploads", "logo")
    ALLOWED_LOGO_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}

    # Certificado digital del SRI (.p12/.pfx) y XML de comprobantes
    SRI_CERT_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "uploads", "sri")

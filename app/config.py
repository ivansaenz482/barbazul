import os
from datetime import timedelta

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _database_url():
    url = os.getenv("DATABASE_URL", "").strip()
    if url:
        if url.startswith("mysql://"):
            url = url.replace("mysql://", "mysql+pymysql://", 1)
        return url
    # SQLite local por defecto (no requiere instalar MySQL para probar)
    os.makedirs(os.path.join(BASE_DIR, "instance"), exist_ok=True)
    ruta = os.path.join(BASE_DIR, "instance", "panel.db").replace("\\", "/")
    return f"sqlite:///{ruta}"


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-panel-cambiar-en-produccion")
    SQLALCHEMY_DATABASE_URI = _database_url()
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    BEHIND_PROXY = os.getenv("BEHIND_PROXY", "0") == "1"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = BEHIND_PROXY
    PERMANENT_SESSION_LIFETIME = timedelta(hours=12)
    REMEMBER_COOKIE_DURATION = timedelta(days=14)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_SECURE = BEHIND_PROXY

    WTF_CSRF_TIME_LIMIT = None

    APP_NAME = os.getenv("APP_NAME", "NovaSysT Panel Maestro").strip() or "NovaSysT Panel Maestro"
    APP_VERSION = os.getenv("APP_VERSION", "2026.12").strip() or "2026.12"

    # Tiempo maximo (segundos) al consultar /api/metricas de cada cliente
    METRICAS_TIMEOUT = int(os.getenv("METRICAS_TIMEOUT", "8"))

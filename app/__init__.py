from datetime import date, datetime

from flask import Flask, render_template
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import Config
from app.extensions import csrf, db, login_manager


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)

    if app.config.get("BEHIND_PROXY"):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)

    # Modelos (para que SQLAlchemy los registre antes de create_all)
    from app import models  # noqa: F401

    from app.routes.auth import auth_bp
    from app.routes.clients import clients_bp
    from app.routes.dashboard import dashboard_bp
    from app.routes.metrics import metrics_bp
    from app.routes.payments import payments_bp
    from app.routes.settings import settings_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(clients_bp)
    app.register_blueprint(payments_bp)
    app.register_blueprint(metrics_bp)
    app.register_blueprint(settings_bp)

    with app.app_context():
        db.create_all()
        from app.services.migraciones import asegurar_esquema_panel
        asegurar_esquema_panel()

    @app.template_filter("money")
    def money_filter(valor):
        try:
            return f"${float(valor or 0):,.2f}"
        except (TypeError, ValueError):
            return "$0.00"

    @app.template_filter("fecha")
    def fecha_filter(valor):
        if not valor:
            return "—"
        if isinstance(valor, (date, datetime)):
            return valor.strftime("%d/%m/%Y")
        return str(valor)

    @app.template_filter("fecha_hora")
    def fecha_hora_filter(valor):
        if not valor:
            return "—"
        if isinstance(valor, datetime):
            return valor.strftime("%d/%m/%Y %H:%M")
        if isinstance(valor, date):
            return valor.strftime("%d/%m/%Y")
        return str(valor)

    @app.template_filter("hace")
    def hace_filter(valor):
        if not isinstance(valor, datetime):
            return "—"
        delta = datetime.now() - valor
        segundos = max(0, int(delta.total_seconds()))
        if segundos < 60:
            return "hace unos segundos"
        minutos = segundos // 60
        if minutos < 60:
            return f"hace {minutos} min"
        horas = minutos // 60
        if horas < 24:
            return f"hace {horas} h"
        dias = horas // 24
        return f"hace {dias} día{'s' if dias != 1 else ''}"

    @app.context_processor
    def inject_globals():
        return {
            "app_name": app.config.get("APP_NAME", "NovaSysT Panel Maestro"),
            "app_version": app.config.get("APP_VERSION", ""),
            "hoy": date.today(),
            "anio_actual": date.today().year,
        }

    @app.errorhandler(404)
    def not_found(_e):
        return render_template("error.html", codigo=404,
                               mensaje="La página que buscas no existe."), 404

    @app.errorhandler(500)
    def server_error(_e):
        db.session.rollback()
        return render_template("error.html", codigo=500,
                               mensaje="Ocurrió un error interno. Intenta de nuevo."), 500

    return app

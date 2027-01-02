from flask import Flask
from app.config import Config
from app.extensions import db, login_manager


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    # Detras de un proxy con HTTPS (Nginx / Railway), respetar X-Forwarded-*.
    if app.config.get("BEHIND_PROXY"):
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    # Inicializar extensiones
    db.init_app(app)
    login_manager.init_app(app)

    # Registrar rutas (blueprints)
    from app.routes.main import main_bp
    from app.routes.auth import auth_bp
    from app.routes.products import products_bp
    from app.routes.customers import customers_bp
    from app.routes.sales import sales_bp
    from app.routes.dashboard import dashboard_bp
    from app.routes.reports import reports_bp
    from app.routes.purchases import purchases_bp
    from app.routes.supplier_orders import supplier_orders_bp
    from app.routes.settings import settings_bp
    from app.routes.sellers import sellers_bp
    from app.routes.employees import employees_bp
    from app.routes.expenses import expenses_bp
    from app.routes.hr import hr_bp
    from app.routes.push import push_bp
    from app.routes.alerts import alerts_bp
    from app.routes.backups import backups_bp
    from app.routes.users import users_bp
    from app.routes.guides import guides_bp
    from app.routes.dispatch import despachos_bp
    from app.routes.caja import caja_bp
    from app.routes.sri import sri_bp
    from app.routes.transfers import transfers_bp
    from app.routes.importar import importar_bp
    from app.routes.cajas import cajas_bp
    from app.routes.conteos import conteos_bp
    from app.routes.ia import ia_bp
    from app.routes.metricas import metricas_bp
    from app.routes.control import control_bp
    from app.routes.historial import historial_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(products_bp)
    app.register_blueprint(customers_bp)
    app.register_blueprint(sales_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(purchases_bp)
    app.register_blueprint(supplier_orders_bp)
    app.register_blueprint(settings_bp)
    app.register_blueprint(sellers_bp)
    app.register_blueprint(employees_bp)
    app.register_blueprint(expenses_bp)
    app.register_blueprint(hr_bp)
    app.register_blueprint(push_bp)
    app.register_blueprint(alerts_bp)
    app.register_blueprint(backups_bp)
    app.register_blueprint(users_bp)
    app.register_blueprint(guides_bp)
    app.register_blueprint(despachos_bp)
    app.register_blueprint(caja_bp)
    app.register_blueprint(sri_bp)
    app.register_blueprint(transfers_bp)
    app.register_blueprint(importar_bp)
    app.register_blueprint(cajas_bp)
    app.register_blueprint(conteos_bp)
    app.register_blueprint(ia_bp)
    app.register_blueprint(metricas_bp)
    app.register_blueprint(control_bp)
    app.register_blueprint(historial_bp)

    # Ajustes de esquema idempotentes (por si el comando de inicio de produccion
    # no ejecuta las migraciones). Nunca impide que la app arranque.
    from app.esquema import aplicar_ajustes_al_arrancar
    aplicar_ajustes_al_arrancar(app)

    # Control remoto / licencia (debe registrarse antes del filtro CSRF para
    # responder con el aviso de licencia antes de validar formularios).
    from app.licencia import init_licencia
    init_licencia(app)

    # Manejo simple de errores de permisos
    @app.errorhandler(403)
    def forbidden(e):
        return render_template_error(
            "No tienes permiso para ver esta página. Contacta al administrador.", 403
        )

    @app.context_processor
    def inject_globals():
        from datetime import datetime
        from flask import url_for
        logo_url = url_for("static", filename="img/logo_novasyst_square.png")
        logo_disponible = False
        system_name = "NovaSysT"
        fondo_sistema = "azul"
        color_ui = None
        paleta_colores = []
        try:
            from app.models import CompanySetting
            from app.utils import resolver_ruta_upload, FONDOS_SISTEMA, PALETA_COLORES, datos_color
            paleta_colores = PALETA_COLORES
            company = CompanySetting.actual()
            if company and resolver_ruta_upload(company.logo_path, app.config["LOGO_FOLDER"]):
                logo_url = url_for("settings.company_logo")
                logo_disponible = True
            if company and company.system_name:
                system_name = company.system_name
            if company and company.color_fondo in FONDOS_SISTEMA:
                fondo_sistema = company.color_fondo
            try:
                from flask_login import current_user as _cu
                if _cu.is_authenticated and getattr(_cu, "color", None):
                    color_ui = datos_color(_cu.color)
            except Exception:
                pass
        except Exception:
            pass
        # Datos de la empresa emisora. Prioridad: configuracion SRI; si no hay,
        # los valores por defecto de Config (editables por variables de entorno).
        empresa = {
            "nombre": app.config.get("EMPRESA_NOMBRE", "SALINAS ESCOBAR IRMA LILIANA"),
            "ruc": app.config.get("EMPRESA_RUC", "1803620234001"),
            "direccion": app.config.get("EMPRESA_DIRECCION", ""),
            "telefono": app.config.get("EMPRESA_TELEFONO", ""),
            "email": app.config.get("EMPRESA_EMAIL", ""),
            "ciudad": app.config.get("EMPRESA_CIUDAD", "Guayaquil, Ecuador"),
            "nombre_comercial": app.config.get("EMPRESA_NOMBRE_COMERCIAL", ""),
            "establecimiento": "001",
            "punto_emision": "001",
        }
        try:
            from app.models.sri import SriConfig
            cfg = SriConfig.actual()
            if cfg:
                empresa.update({
                    "nombre": cfg.razon_social or empresa["nombre"],
                    "ruc": cfg.ruc or empresa["ruc"],
                    "direccion": cfg.direccion_matriz or empresa["direccion"],
                    "telefono": cfg.telefono or empresa["telefono"],
                    "email": cfg.email or empresa["email"],
                    "nombre_comercial": cfg.nombre_comercial or "",
                    "establecimiento": cfg.establecimiento or "001",
                    "punto_emision": cfg.punto_emision or "001",
                })
        except Exception:
            pass
        try:
            from app.stock import etiqueta_ubicacion, listar_ubicaciones, stock_en
            ubicaciones = listar_ubicaciones()
            ubicacion_label = etiqueta_ubicacion
        except Exception:
            ubicaciones = [("local", "Bodega Local"), ("matriz", "Bodega Matriz")]
            ubicacion_label = lambda u: {"local": "Bodega Local", "matriz": "Bodega Matriz"}.get(u, u or "—")
            stock_en = lambda p, u: (p.current_stock or 0)
        return {"current_year": datetime.now().year, "company_logo_url": logo_url,
                "company_logo_disponible": logo_disponible,
                "fondo_sistema": fondo_sistema,
                "color_ui": color_ui, "paleta_colores": paleta_colores,
                "system_name": system_name, "empresa": empresa, "ubicaciones": ubicaciones,
                "ubicacion_label": ubicacion_label, "stock_en": stock_en}

    # =================================================================
    # SEGURIDAD: cabeceras HTTP, proteccion CSRF y anti-fijacion de sesion
    # =================================================================
    import secrets
    from flask import request, session

    # Endpoints que aceptan POST sin token CSRF (login: evita problemas de cache PWA;
    # API biometrica: el programa puente local se autentica con su clave de dispositivo).
    CSRF_EXENTOS = {
        "auth.login", "control.api_control",
        "hr.biometrico_heartbeat", "hr.biometrico_plantillas", "hr.biometrico_marcar",
    }

    @app.before_request
    def _proteger_csrf():
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            if request.endpoint in CSRF_EXENTOS:
                return
            token = session.get("csrf_token")
            enviado = request.form.get("csrf_token") or request.headers.get("X-CSRFToken")
            if not token or not enviado or not secrets.compare_digest(str(token), str(enviado)):
                return render_template_error(
                    "Token de seguridad inválido o expirado. Recarga la página (F5) e inténtalo de nuevo.", 400
                )

    @app.context_processor
    def _inyectar_csrf():
        tok = session.get("csrf_token")
        if not tok:
            tok = secrets.token_urlsafe(32)
            session["csrf_token"] = tok
        return {"csrf_token": tok}

    @app.after_request
    def _cabeceras_seguridad(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "img-src 'self' data: blob: https://api.qrserver.com; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "font-src 'self' data: https://cdn.jsdelivr.net; "
            "connect-src 'self'; frame-ancestors 'self'; base-uri 'self'; "
            "form-action 'self'; object-src 'none'",
        )
        if app.config.get("BEHIND_PROXY"):
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return resp

    return app


def render_template_error(message, code):
    from flask import render_template
    return render_template("error.html", message=message), code

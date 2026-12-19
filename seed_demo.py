"""
Solo para probar el panel localmente con datos de ejemplo.

Uso (PowerShell):
    $env:DEMO_SEED="1"
    $env:DEMO_ADMIN_EMAIL="admin@novasystec.pro"
    $env:DEMO_ADMIN_PASSWORD="UnaClaveSegura123"
    python seed_demo.py

NUNCA lo ejecutes contra la base de datos de producción.
"""
import os
import random
import secrets
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal

if os.getenv("DEMO_SEED") != "1":
    print("Cancelado: define DEMO_SEED=1 para cargar datos de demostración.")
    sys.exit(0)

from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import Admin, Cliente, Metrica, Pago, PALETA  # noqa: E402
from app.services.panel import add_months  # noqa: E402

app = create_app()

with app.app_context():
    admin = Admin.query.first()
    if not admin:
        email = os.getenv("DEMO_ADMIN_EMAIL", "").strip().lower()
        password = os.getenv("DEMO_ADMIN_PASSWORD", "")
        if not email or len(password) < 8:
            print("Define DEMO_ADMIN_EMAIL y DEMO_ADMIN_PASSWORD (mínimo 8 caracteres).")
            sys.exit(1)
        admin = Admin(nombre="Administrador NovaSysT", email=email, activo=True)
        admin.set_password(password)
        db.session.add(admin)
        db.session.commit()
        print("Administrador demo creado:", email)

    if Cliente.query.count() > 0:
        print("La base ya tiene clientes; no se agregaron datos demo.")
        sys.exit(0)

    hoy = date.today()
    demo = [
        dict(
            nombre_comercial="E&S Motor Part's",
            razon_social="Salinas Escobar Irma Liliana",
            ruc="1803620234001",
            contacto_nombre="Irma Salinas",
            contacto_email="ventas@esmotorparts.ec",
            contacto_telefono="0999465162",
            direccion="CCOP. Ficoa de Montalvo Solar 3 y SN, Pascuales, Guayaquil",
            plan="mensual", precio=Decimal("32.00"), estado="activo",
            app_url="https://esmotorparts.novasystec.pro",
            proximo_pago=add_months(hoy, 1), color="#0E7490",
            notas="Cliente piloto. Pendiente cargar certificado .p12 del SRI.",
            metrica=dict(ok=True, usuarios_activos=3, ventas_mes=Decimal("1845.60"),
                         facturas_mes=38, notas_venta_mes=21, productos_total=412,
                         productos_stock_bajo=5, certificado_vence=date(2028, 5, 10),
                         certificado_estado="vigente", sri_ambiente="Pruebas",
                         ultimo_respaldo=hoy - timedelta(days=1), version="2026.12"),
        ),
        dict(
            nombre_comercial="Distribuidora Andina",
            razon_social="Distribuidora Andina S.A.",
            ruc="0993123456001",
            contacto_nombre="Carlos Vera",
            contacto_email="admin@distandina.ec",
            contacto_telefono="0987654321",
            direccion="Guayaquil, Ecuador",
            plan="anual", precio=Decimal("335.00"), estado="activo",
            app_url="https://distandina.novasystec.pro",
            proximo_pago=add_months(hoy, 4), color="#2563EB",
            notas="Plan anual pagado.",
            metrica=dict(ok=True, usuarios_activos=6, ventas_mes=Decimal("7420.15"),
                         facturas_mes=96, notas_venta_mes=44, productos_total=1280,
                         productos_stock_bajo=12, certificado_vence=date(2027, 8, 22),
                         certificado_estado="vigente", sri_ambiente="Producción",
                         ultimo_respaldo=hoy, version="2026.12"),
        ),
        dict(
            nombre_comercial="Farmacia San José",
            razon_social="Farmacia San José",
            ruc="0923456789001",
            contacto_nombre="María Torres",
            contacto_email="maria@farmaciasanjose.ec",
            contacto_telefono="0991112233",
            direccion="Durán, Guayas",
            plan="mensual", precio=Decimal("32.00"), estado="prueba",
            app_url="https://farmaciasanjose.novasystec.pro",
            proximo_pago=hoy + timedelta(days=14), color="#7C3AED",
            notas="En período de prueba de 15 días.",
            metrica=None,
        ),
        dict(
            nombre_comercial="Taller El Rápido",
            razon_social="Taller Automotriz El Rápido",
            ruc="0912345678001",
            contacto_nombre="Jorge Paredes",
            contacto_email="jorge@tallerlrapido.ec",
            contacto_telefono="0982223344",
            direccion="Samborondón, Guayas",
            plan="mensual", precio=Decimal("32.00"), estado="activo",
            app_url="https://tallerlrapido.novasystec.pro",
            proximo_pago=hoy + timedelta(days=3), color="#EA580C",
            notas="",
            metrica=dict(ok=False, error="Sin conexión: ConnectionError"),
        ),
    ]

    for i, datos in enumerate(demo):
        m_info = datos.pop("metrica")
        cliente = Cliente(**datos, fecha_inicio=add_months(hoy, -5),
                          metricas_token=secrets.token_urlsafe(32),
                          control_token=secrets.token_urlsafe(32),
                          modo_sistema="activo")
        db.session.add(cliente)
        db.session.flush()

        # Pagos historicos para la grafica
        if cliente.plan == "anual":
            base = add_months(hoy, -2)
            pago = Pago(
                cliente_id=cliente.id, monto=Decimal("335.00"), fecha_pago=base,
                periodo_desde=base, periodo_hasta=add_months(base, 12),
                metodo="transferencia", referencia="TRF-ANUAL-00%d" % (i + 1),
                creado_por=admin.id,
            )
            db.session.add(pago)
        else:
            for k in range(6):
                if cliente.estado == "prueba" and k >= 1:
                    continue
                fecha_pago = add_months(hoy, -k)
                if fecha_pago.month == 12:
                    fecha_pago = fecha_pago.replace(day=min(fecha_pago.day, 28))
                pago = Pago(
                    cliente_id=cliente.id,
                    monto=Decimal("32.00") if cliente.estado != "prueba" else Decimal("32.00"),
                    fecha_pago=min(fecha_pago, hoy),
                    periodo_desde=fecha_pago,
                    periodo_hasta=add_months(fecha_pago, 1),
                    metodo="transferencia",
                    referencia="TRF-%04d" % (1000 + i * 10 + k),
                    creado_por=admin.id,
                )
                db.session.add(pago)
            if cliente.estado == "prueba":
                pago = Pago(
                    cliente_id=cliente.id, monto=Decimal("0.00"), fecha_pago=hoy - timedelta(days=3),
                    periodo_desde=hoy - timedelta(days=3), periodo_hasta=hoy + timedelta(days=14),
                    metodo="otro", referencia="PRUEBA", creado_por=admin.id,
                )
                db.session.add(pago)

        # Metricas de ejemplo
        if m_info:
            for dias in (3, 2, 1, 0):
                capturada = datetime.now() - timedelta(days=dias, hours=dias)
                if m_info.get("ok"):
                    m = Metrica(
                        cliente_id=cliente.id, capturada_en=capturada, ok=True,
                        estado_texto="ok", codigo_http=200, latencia_ms=random.randint(120, 380),
                        usuarios_activos=m_info["usuarios_activos"],
                        ventas_mes=m_info["ventas_mes"], facturas_mes=m_info["facturas_mes"],
                        notas_venta_mes=m_info["notas_venta_mes"],
                        productos_total=m_info["productos_total"],
                        productos_stock_bajo=m_info["productos_stock_bajo"],
                        ultimo_acceso=capturada - timedelta(minutes=8),
                        certificado_vence=m_info["certificado_vence"],
                        certificado_estado=m_info["certificado_estado"],
                        sri_ambiente=m_info["sri_ambiente"],
                        ultimo_respaldo=m_info["ultimo_respaldo"],
                        version=m_info["version"],
                    )
                else:
                    m = Metrica(
                        cliente_id=cliente.id, capturada_en=capturada, ok=False,
                        estado_texto="error", latencia_ms=8000,
                        mensaje_error=m_info.get("error", "Sin conexión"),
                        version="2026.12",
                    )
                db.session.add(m)

    db.session.commit()
    print("Datos demo cargados: %d clientes." % Cliente.query.count())

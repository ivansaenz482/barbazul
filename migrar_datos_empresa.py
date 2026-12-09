"""
Actualiza los datos de la empresa emisora (razon social y RUC).

Los datos se guardan en la tabla `sri_config`, que es la fuente oficial para
facturas electronicas, RIDEs, guias, recibos y reportes imprimibles.

Uso local:        python migrar_datos_empresa.py
Demo:             set DB_NAME=sistema_inventario_huang_demo && python migrar_datos_empresa.py
Nube (Railway):   set DATABASE_URL=... && python migrar_datos_empresa.py
"""
from app import create_app
from app.extensions import db
from app.models import CompanySetting
from app.models.sri import SriConfig
import os

NOMBRE = "SALINAS ESCOBAR IRMA LILIANA"
RUC = "1803620234001"
NOMBRE_COMERCIAL = "E&S MOTOR PART'S"
DIRECCION = "CCOP. FICOA DE MONTALVO SOLAR 3 Y SN, PASCUALES, GUAYAQUIL, GUAYAS"
TELEFONO = "0999465162"
SISTEMA = "NovaSysT"
LOGO = "logo_novasyst_2026.png"

app = create_app()

if __name__ == "__main__":
    with app.app_context():
        print("Base: " + app.config["DB_NAME"])
        db.create_all()

        cfg = SriConfig.actual()
        if not cfg:
            cfg = SriConfig()
            db.session.add(cfg)

        # Estos dos datos se actualizan siempre (es el cambio solicitado).
        cfg.ruc = RUC
        cfg.razon_social = NOMBRE

        # El resto solo se completa si estaba vacio, para no borrar datos
        # ya configurados por el negocio.
        if not cfg.nombre_comercial or cfg.nombre_comercial in (NOMBRE, "REPUESTOS Y ACCESORIOS DE MOTO Y BICICLETAS HUANG"):
            cfg.nombre_comercial = NOMBRE_COMERCIAL
        if not cfg.direccion_matriz or cfg.direccion_matriz == "Calle 38 y Av. 0818 y Calle E":
            cfg.direccion_matriz = DIRECCION
        if not cfg.telefono or cfg.telefono == "0979698202":
            cfg.telefono = TELEFONO
        if not cfg.establecimiento:
            cfg.establecimiento = "001"
        if not cfg.punto_emision:
            cfg.punto_emision = "001"
        if not cfg.ambiente:
            cfg.ambiente = "1"  # Pruebas hasta que el SRI autorice produccion

        db.session.commit()
        print("Empresa actualizada:")
        print(f"  Razon social: {cfg.razon_social}")
        print(f"  RUC:          {cfg.ruc}")
        print(f"  Ambiente SRI: {cfg.ambiente_label()}")

        # Nombre comercial del sistema (marca). Solo se completa si esta vacio.
        company = CompanySetting.actual()
        if not company:
            company = CompanySetting()
            db.session.add(company)
        if not company.system_name:
            company.system_name = SISTEMA
        # Logo de la marca NovaSysT. Reemplaza el logo viejo de BARBAZUL si
        # todavia esta configurado; si el negocio subio otro logo, se respeta.
        logo_viejo = (company.logo_path or "").lower()
        if (not company.logo_path or "barbazul" in logo_viejo
                or "whatsapp" in logo_viejo or "186d876e" in logo_viejo):
            company.logo_path = LOGO
        # Si el logo guardado ya no existe (p. ej. tras un redeploy en la nube),
        # se limpia para que la app use el logo de NovaSysT incluido en static.
        elif not os.path.exists(company.logo_path) and not os.path.exists(
                os.path.join(app.config["LOGO_FOLDER"], os.path.basename(company.logo_path))):
            company.logo_path = LOGO
        db.session.commit()
        print(f"  Sistema:      {company.system_name}")
        print(f"  Logo:         {company.logo_path or 'logo NovaSysT por defecto'}")

        print("Listo.")

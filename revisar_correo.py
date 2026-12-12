"""
Revisa el correo de los proveedores y guarda las facturas XML nuevas.

Uso manual:
    python revisar_correo.py

Para programarlo a diario en Railway (Cron Job) o en Windows (Programador de
tareas), ejecuta ese mismo comando. Requiere las variables IMAP_* configuradas.
"""
from app import create_app
from app.correo_sri import CorreoError, configurado, escanear

app = create_app()

with app.app_context():
    if not configurado():
        print("Falta configurar IMAP_HOST, IMAP_USER e IMAP_PASSWORD.")
        raise SystemExit(1)
    try:
        resumen = escanear()
    except CorreoError as error:
        print(f"Error: {error}")
        raise SystemExit(2)

    print(f"Correos revisados: {resumen['correos']}")
    print(f"Facturas nuevas:   {resumen['nuevos']}")
    print(f"Repetidas:         {resumen['repetidos']}")
    print(f"Sin XML:           {resumen['sin_xml']}")
    if resumen["errores"]:
        print("Archivos con error:")
        for error in resumen["errores"]:
            print(" -", error)

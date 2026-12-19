"""
Herramienta de administración del Panel Maestro NovaSysT (uso por consola).

Se ejecuta en la Consola del servicio (Railway) o en local:

    python admin_tool.py                       # lista los administradores (usuario/correo)
    python admin_tool.py crear --email correo@dominio.com --random --nombre "Tu Nombre"
    python admin_tool.py reset --email correo@dominio.com --password "NuevaClaveSegura123"
    python admin_tool.py reset --email correo@dominio.com --random

Las contraseñas se guardan cifradas (scrypt); no se pueden recuperar, solo
establecer una nueva. Este script no se expone por internet.
"""
import argparse
import secrets
import string
import sys

from app import create_app
from app.extensions import db
from app.models import Admin

CARACTERES_CLAVE = string.ascii_letters + string.digits + "!@#$%&*?"


def generar_password(longitud=16):
    clave = [
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
        secrets.choice("!@#$%&*?"),
    ]
    clave += [secrets.choice(CARACTERES_CLAVE) for _ in range(max(0, longitud - 4))]
    secrets.SystemRandom().shuffle(clave)
    return "".join(clave)


def listar_admins():
    admins = Admin.query.order_by(Admin.id.asc()).all()
    if not admins:
        print("No hay administradores registrados. Usa: python admin_tool.py crear --email ... --random")
        return
    print("Administradores del Panel Maestro:")
    print(f"{'ID':<4} {'CORREO / USUARIO':<34} {'NOMBRE':<28} {'ACTIVO':<7} ULTIMO ACCESO")
    for a in admins:
        ultimo = a.ultimo_acceso.strftime("%d/%m/%Y %H:%M") if a.ultimo_acceso else "-"
        print(f"{a.id:<4} {(a.email or ''):<34} {(a.nombre or '')[:28]:<28} {'si' if a.activo else 'no':<7} {ultimo}")


def crear_admin(args):
    email = (args.email or "").strip().lower()
    nombre = (args.nombre or "").strip() or "Administrador NovaSysT"
    if not email or "@" not in email:
        print("ERROR: indica un correo válido con --email.")
        return 1
    if Admin.query.filter(db.func.lower(Admin.email) == email).first():
        print("ERROR: ya existe un administrador con ese correo. Usa 'reset' para cambiar su contraseña.")
        return 1
    if args.random or not args.password:
        password = generar_password()
        generada = True
    else:
        password = args.password
        generada = False
    if len(password) < 8:
        print("ERROR: la contraseña debe tener al menos 8 caracteres.")
        return 1
    admin = Admin(nombre=nombre, email=email, activo=True)
    admin.set_password(password)
    db.session.add(admin)
    db.session.commit()
    print(f"Administrador creado: {email}")
    if generada:
        print(f"Contraseña generada (cópiala ahora, no se vuelve a mostrar): {password}")
    return 0


def reset_admin(args):
    email = (args.email or "").strip().lower()
    if email:
        admin = Admin.query.filter(db.func.lower(Admin.email) == email).first()
    else:
        admins = Admin.query.order_by(Admin.id.asc()).all()
        if len(admins) == 1:
            admin = admins[0]
        elif len(admins) > 1:
            print("ERROR: hay varios administradores; indica cuál con --email (mira la lista con 'python admin_tool.py').")
            return 1
        else:
            admin = None

    if not admin:
        print("ERROR: no se encontró ese administrador." if email else "ERROR: no hay administradores registrados.")
        return 1

    if args.random or not args.password:
        password = generar_password()
        generada = True
    else:
        password = args.password
        generada = False
    if len(password) < 8:
        print("ERROR: la contraseña debe tener al menos 8 caracteres.")
        return 1

    admin.set_password(password)
    admin.activo = True
    db.session.commit()
    print(f"Contraseña actualizada para: {admin.email} ({admin.nombre})")
    print("El usuario para iniciar sesión es ese mismo correo.")
    if generada:
        print(f"Contraseña generada (cópiala ahora, no se vuelve a mostrar): {password}")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Administración del Panel Maestro NovaSysT")
    sub = parser.add_subparsers(dest="comando")

    sub.add_parser("listar", help="Lista los administradores (correo/usuario y nombre)")

    p_crear = sub.add_parser("crear", help="Crea un administrador nuevo")
    p_crear.add_argument("--email", required=True)
    p_crear.add_argument("--nombre", default="Administrador NovaSysT")
    p_crear.add_argument("--password", default="")
    p_crear.add_argument("--random", action="store_true", help="Genera una contraseña aleatoria y la muestra")

    p_reset = sub.add_parser("reset", help="Cambia la contraseña de un administrador")
    p_reset.add_argument("--email", default="", help="Correo del administrador (opcional si solo hay uno)")
    p_reset.add_argument("--password", default="")
    p_reset.add_argument("--random", action="store_true", help="Genera una contraseña aleatoria y la muestra")

    args = parser.parse_args()
    app = create_app()
    with app.app_context():
        if args.comando == "crear":
            codigo = crear_admin(args)
        elif args.comando == "reset":
            codigo = reset_admin(args)
        else:
            listar_admins()
            codigo = 0
    sys.exit(codigo)


if __name__ == "__main__":
    main()

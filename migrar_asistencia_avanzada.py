"""
Migracion: mejoras del control de asistencia.

Agrega a `employees`:
  - pin_hash, work_start, work_end, lunch_minutes, tolerance_minutes, work_days

Agrega a `attendance`:
  - source, edited_by, edited_at, ip

Ademas:
  - Elimina registros duplicados por empleado/dia (conserva el mas completo).
  - Crea el indice unico (employee_id, date) para que no se dupliquen.

La app tambien aplica estas columnas sola al arrancar (app/esquema.py), pero este
script ademas limpia duplicados antes de crear el indice.

Uso local:  python migrar_asistencia_avanzada.py
En Railway: se ejecuta automaticamente al iniciar (Procfile / start command).
"""
from sqlalchemy import inspect, text

from app import create_app
from app.esquema import asegurar_columnas_asistencia, crear_indice_unico
from app.extensions import db
from app.models import Attendance

app = create_app()


def _quitar_duplicados():
    duplicados = db.session.execute(text(
        "SELECT employee_id, date, COUNT(*) AS total FROM attendance "
        "GROUP BY employee_id, date HAVING COUNT(*) > 1"
    )).fetchall()
    for empleado_id, dia, _total in duplicados:
        registros = (Attendance.query
                     .filter_by(employee_id=empleado_id, date=dia)
                     .all())
        conservar = max(
            registros,
            key=lambda r: (
                r.check_out is not None,
                r.lunch_in is not None,
                r.lunch_out is not None,
                r.notes is not None,
                r.attendance_id,
            ),
        )
        for reg in registros:
            if reg.attendance_id != conservar.attendance_id:
                db.session.delete(reg)
        print(f"  Duplicado corregido: empleado {empleado_id}, {dia}")
    db.session.commit()


def main():
    with app.app_context():
        print("Base: " + app.config["DB_NAME"])
        db.create_all()

        print("Columnas de empleados y asistencia:")
        asegurar_columnas_asistencia(crear_indice=False)

        print("Duplicados:")
        _quitar_duplicados()

        print("Indice unico:")
        crear_indice_unico()

        print("Listo. Asistencia avanzada instalada.")


if __name__ == "__main__":
    main()

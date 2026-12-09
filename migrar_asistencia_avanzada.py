"""
Migracion: mejoras del control de asistencia.

Agrega a `employees`:
  - pin_hash, work_start, work_end, lunch_minutes, tolerance_minutes, work_days

Agrega a `attendance`:
  - source, edited_by, edited_at, ip

Ademas:
  - Elimina registros duplicados por empleado/dia (conserva el mas completo).
  - Crea el indice unico (employee_id, date) para que no se dupliquen.

Uso local:  python migrar_asistencia_avanzada.py
En Railway: se ejecuta automaticamente al iniciar (Procfile / start command).
"""
from sqlalchemy import inspect, text

from app import create_app
from app.extensions import db
from app.models import Attendance

app = create_app()


def _columnas(inspector, tabla):
    return {c["name"] for c in inspector.get_columns(tabla)}


def _agregar_columna(tabla, columna, definicion):
    inspector = inspect(db.engine)
    if columna not in _columnas(inspector, tabla):
        db.session.execute(text(f"ALTER TABLE {tabla} ADD COLUMN {columna} {definicion}"))
        db.session.commit()
        print(f"  + {tabla}.{columna}")
    else:
        print(f"  = {tabla}.{columna} (ya existe)")


def main():
    with app.app_context():
        print("Base: " + app.config["DB_NAME"])
        db.create_all()

        print("Columnas de empleados:")
        _agregar_columna("employees", "pin_hash", "VARCHAR(255) NULL")
        _agregar_columna("employees", "work_start", "TIME NULL")
        _agregar_columna("employees", "work_end", "TIME NULL")
        _agregar_columna("employees", "lunch_minutes", "INT NULL DEFAULT 60")
        _agregar_columna("employees", "tolerance_minutes", "INT NULL DEFAULT 10")
        _agregar_columna("employees", "work_days", "VARCHAR(20) NULL DEFAULT '1,2,3,4,5'")

        print("Columnas de asistencia:")
        _agregar_columna("attendance", "source", "VARCHAR(20) NULL DEFAULT 'manual'")
        _agregar_columna("attendance", "edited_by", "INT NULL")
        _agregar_columna("attendance", "edited_at", "DATETIME NULL")
        _agregar_columna("attendance", "ip", "VARCHAR(45) NULL")

        # Valores por defecto para registros existentes
        db.session.execute(text(
            "UPDATE employees SET work_days = '1,2,3,4,5' "
            "WHERE work_days IS NULL OR work_days = ''"
        ))
        db.session.execute(text(
            "UPDATE attendance SET source = 'manual' WHERE source IS NULL OR source = ''"
        ))
        db.session.commit()

        # Quitar duplicados antes de crear el indice unico
        duplicados = db.session.execute(text(
            "SELECT employee_id, date, COUNT(*) AS total FROM attendance "
            "GROUP BY employee_id, date HAVING COUNT(*) > 1"
        )).fetchall()
        for empleado_id, dia, _total in duplicados:
            registros = (Attendance.query
                         .filter_by(employee_id=empleado_id, date=dia)
                         .order_by(Attendance.attendance_id.desc()).all())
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

        # Indice unico (un solo registro por empleado y dia)
        inspector = inspect(db.engine)
        indices = {i["name"] for i in inspector.get_indexes("attendance")}
        if "uq_attendance_employee_date" not in indices:
            try:
                db.session.execute(text(
                    "CREATE UNIQUE INDEX uq_attendance_employee_date "
                    "ON attendance (employee_id, date)"
                ))
                db.session.commit()
                print("  + indice unico (employee_id, date)")
            except Exception as e:
                db.session.rollback()
                print(f"  ! No se pudo crear el indice unico: {e}")
        else:
            print("  = indice unico (ya existe)")

        print("Listo. Asistencia avanzada instalada.")


if __name__ == "__main__":
    main()

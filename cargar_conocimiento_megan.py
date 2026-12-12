"""
Carga el paquete inicial de respuestas de MEGAN.

Uso:
    python cargar_conocimiento_megan.py

No duplica preguntas existentes, así que se puede ejecutar varias veces.
"""
from app import create_app
from app.megan_inicial import cargar

app = create_app()

with app.app_context():
    nuevas, existentes = cargar()
    print(f"Respuestas nuevas: {nuevas}")
    print(f"Ya existían:       {existentes}")
    print("Listo. Puedes editar las respuestas en Administración → MEGAN (aprendizaje).")

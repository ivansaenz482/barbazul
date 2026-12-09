web: python migrar_datos_empresa.py && python migrar_arqueo_caja.py && python migrar_asistencia_avanzada.py && gunicorn wsgi:app --bind 0.0.0.0:$PORT --workers 3 --threads 4 --timeout 120

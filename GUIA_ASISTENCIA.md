# Control de Asistencia — NovaSysT

Mejoras instaladas: PIN, un registro por día, secuencia de marcado, horarios con
tardanzas/horas extra, reportes y pre-nómina.

---

## 1. Configurar al empleado

**RRHH → Personal → Editar**

| Campo | Para qué sirve |
|---|---|
| Hora de entrada / salida | Base para calcular atrasos, salida anticipada y horas extra |
| Almuerzo (minutos) | Se descuenta del total de horas |
| Tolerancia (minutos) | Atraso permitido antes de contarlo (por defecto 10) |
| Días laborables | Se usan para calcular ausencias en el reporte |
| PIN (4 a 6 dígitos) | Obligatorio para marcar por QR |

Sin horario, la asistencia se sigue registrando pero **no** calcula atrasos ni extra.

---

## 2. Marcación del personal (QR)

1. El empleado escanea el QR impreso (`RRHH → QR de Asistencia`).
2. Escribe su PIN y marca: **Entrada → Salir a almorzar → Regreso → Salida**.

Reglas aplicadas:

- Un solo registro por empleado y día. Si vuelve a marcar, se actualiza el mismo.
- No se puede marcar salida sin entrada, ni regreso sin salida a almorzar.
- Si salió a almorzar y no ha regresado, la salida queda bloqueada.
- Tras **5 PIN incorrectos** desde la misma IP, se bloquea 10 minutos.
- Queda guardado el origen (QR/Manual) y la IP de la marcación.

### URL del QR en producción

El QR se genera con la variable de entorno `PUBLIC_URL`. En Railway:

```
PUBLIC_URL=https://novasyst-production.up.railway.app
```

Si se genera desde `localhost`, la pantalla muestra una advertencia en amarillo y el
QR no servirá en los celulares.

---

## 3. Registro manual y correcciones

**RRHH → Asistencia** permite registrar o corregir horas. Si ya existe un registro para
ese empleado y fecha, se actualiza (no se duplica) y queda marcado con el ícono de
lápiz, indicando que fue editado.

---

## 4. Reporte de asistencia

**RRHH → Reporte de Asistencia**

- Resumen por empleado: días, horas, horas esperadas, tardanzas, minutos de atraso,
  salida anticipada, horas extra y ausencias.
- Detalle de cada marcación.
- **Exportar CSV** (abre en Excel) o **Imprimir / PDF**.
- Las vacaciones y permisos **aprobados** no cuentan como ausencia.

Por defecto muestra el mes en curso; se puede filtrar por empleado y rango de fechas.

---

## 5. Pre-nómina

**RRHH → Nómina**

Calcula un **sueldo sugerido** (no paga automáticamente):

```
sueldo base
  − (sueldo / 30 × días de ausencia)
  + (valor hora × 1.5 × horas extra)
  − adelantos pendientes
```

Revisa y ajusta el monto final, marca a quién pagar y confirma. Cada pago se registra
como gasto de categoría **Sueldos** y aparece en `RRHH → Historial de pagos` y en
`Gastos`.

---

## 6. Migración aplicada

`migrar_asistencia_avanzada.py` agrega las columnas nuevas, elimina duplicados
antiguos y crea el índice único `(employee_id, date)`. En local:

```
python migrar_asistencia_avanzada.py
```

En producción, la app también revisa el esquema **al arrancar** (`app/esquema.py`) y
agrega sola cualquier columna que falte, así que un despliegue no se rompe aunque el
comando de inicio del panel de Railway esté desactualizado.

Aun así, lo recomendado es que el **Start Command** del servicio en Railway sea:

```
python migrar_datos_empresa.py && python migrar_arqueo_caja.py && python migrar_asistencia_avanzada.py && gunicorn wsgi:app --bind 0.0.0.0:$PORT --workers 3 --threads 4 --timeout 120
```

Y que exista la variable `PUBLIC_URL` con la dirección pública del sistema.

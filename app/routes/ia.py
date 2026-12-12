from flask import Blueprint, jsonify, request, current_app, render_template, redirect, url_for, flash
from flask_login import login_required, current_user

from app import ia
from app.audit import registrar
from app.extensions import db
from app.models import AsistenteConversacion, AsistenteConocimiento
from app.utils import role_required

ia_bp = Blueprint("asistente", __name__, url_prefix="/asistente")


@ia_bp.route("/estado")
@login_required
@role_required("administrador")
def estado():
    limite = int(current_app.config.get("AI_LIMITE_DIARIO", 60))
    usados = ia.usados_hoy(current_user.user_id)
    return jsonify({
        "nombre": "MEGAN",
        "modo": "ia" if ia._ia_disponible() else "local",
        "modelo": current_app.config.get("AI_MODEL") if ia._ia_disponible() else "",
        "limite": limite,
        "usados": usados,
        "restantes": max(0, limite - usados),
    })


@ia_bp.route("/consulta", methods=["POST"])
@login_required
@role_required("administrador")
def consulta():
    datos = request.get_json(silent=True) or request.form
    pregunta = (datos.get("pregunta") or "").strip()
    if len(pregunta) < 3:
        return jsonify({"error": "Escribe una pregunta un poco más larga."}), 400
    if len(pregunta) > 500:
        pregunta = pregunta[:500]

    limite = int(current_app.config.get("AI_LIMITE_DIARIO", 60))
    usados = ia.usados_hoy(current_user.user_id)
    if usados >= limite:
        return jsonify({
            "error": "Llegaste al límite de consultas de hoy. Intenta mañana.",
            "limite": limite,
        }), 429

    resultado = ia.responder(pregunta)

    conversacion = AsistenteConversacion(
        user_id=current_user.user_id,
        pregunta=pregunta,
        respuesta=resultado["respuesta"],
        modo=resultado["modo"],
        herramientas=", ".join(resultado.get("herramientas", []))[:200],
    )
    db.session.add(conversacion)
    db.session.commit()

    if resultado.get("conocimiento_id"):
        entrada = AsistenteConocimiento.query.get(resultado["conocimiento_id"])
        if entrada:
            entrada.usos = (entrada.usos or 0) + 1
            db.session.commit()

    registrar("ia_consulta", detalle=f"[{resultado['modo']}] {pregunta}", entidad="asistente")

    return jsonify({
        "id": conversacion.id,
        "respuesta": resultado["respuesta"],
        "modo": resultado["modo"],
        "herramientas": resultado.get("herramientas", []),
        "restantes": max(0, limite - usados - 1),
    })


@ia_bp.route("/feedback", methods=["POST"])
@login_required
@role_required("administrador")
def feedback():
    datos = request.get_json(silent=True) or request.form
    try:
        conversacion_id = int(datos.get("id"))
    except (TypeError, ValueError):
        return jsonify({"error": "Conversación inválida."}), 400
    if "util" not in datos:
        return jsonify({"error": "Falta la calificación."}), 400

    conversacion = AsistenteConversacion.query.get(conversacion_id)
    if not conversacion:
        return jsonify({"error": "No existe esa conversación."}), 404

    conversacion.util = bool(datos.get("util"))
    db.session.commit()
    return jsonify({"ok": True, "util": conversacion.util})


# =====================================================================
# Aprendizaje de MEGAN
# =====================================================================

@ia_bp.route("/aprendizaje")
@login_required
@role_required("administrador")
def aprendizaje():
    conocimiento = (AsistenteConocimiento.query
                    .order_by(AsistenteConocimiento.usos.desc(),
                              AsistenteConocimiento.updated_at.desc())
                    .all())
    recientes = (AsistenteConversacion.query
                 .order_by(AsistenteConversacion.created_at.desc())
                 .limit(300).all())

    grupos = {}
    for conversacion in recientes:
        clave = ia.normalizar_pregunta(conversacion.pregunta)
        if not clave:
            continue
        grupo = grupos.get(clave)
        if not grupo:
            grupo = {"pregunta": conversacion.pregunta, "conteo": 0,
                     "ultima": conversacion, "aprendida": False}
            grupos[clave] = grupo
        grupo["conteo"] += 1
    aprendidas = {ia.normalizar_pregunta(c.pregunta) for c in conocimiento}
    for clave, grupo in grupos.items():
        grupo["aprendida"] = clave in aprendidas
    frecuentes = sorted(grupos.values(), key=lambda g: g["conteo"], reverse=True)[:15]

    negativas = [c for c in recientes if c.util is False][:15]
    utiles = [c for c in recientes if c.util is True]

    entrada_editar = None
    editar = request.args.get("editar", "").strip()
    if editar.isdigit():
        entrada_editar = AsistenteConocimiento.query.get(int(editar))

    estadisticas = {
        "conversaciones": AsistenteConversacion.query.count(),
        "utiles": len(utiles),
        "negativas": AsistenteConversacion.query.filter(
            AsistenteConversacion.util.is_(False)).count(),
        "sin_calificar": AsistenteConversacion.query.filter(
            AsistenteConversacion.util.is_(None)).count(),
        "conocimiento": len(conocimiento),
        "usos_aprendidos": sum(c.usos or 0 for c in conocimiento),
    }

    return render_template(
        "asistente_aprendizaje.html",
        conocimiento=conocimiento, frecuentes=frecuentes, negativas=negativas,
        estadisticas=estadisticas, entrada_editar=entrada_editar,
        prefill_pregunta=request.args.get("pregunta", ""),
        prefill_respuesta=request.args.get("respuesta", ""),
        modo="ia" if ia._ia_disponible() else "local",
    )


@ia_bp.route("/aprendizaje", methods=["POST"])
@login_required
@role_required("administrador")
def conocimiento_guardar():
    pregunta = (request.form.get("pregunta") or "").strip()
    respuesta = (request.form.get("respuesta") or "").strip()
    entrada_id = request.form.get("id", "").strip()

    if len(pregunta) < 4 or len(respuesta) < 4:
        flash("Escribe la pregunta y la respuesta (mínimo 4 caracteres).", "danger")
        return redirect(url_for("asistente.aprendizaje"))

    if entrada_id.isdigit():
        entrada = AsistenteConocimiento.query.get(int(entrada_id))
        if not entrada:
            flash("Esa respuesta ya no existe.", "danger")
            return redirect(url_for("asistente.aprendizaje"))
        entrada.pregunta = pregunta[:300]
        entrada.respuesta = respuesta
        entrada.activo = True
    else:
        entrada = AsistenteConocimiento(
            pregunta=pregunta[:300], respuesta=respuesta, activo=True,
            creado_por=current_user.user_id,
        )
        db.session.add(entrada)

    db.session.commit()
    registrar("megan_aprendizaje", detalle=f"Enseñó: {pregunta[:200]}", entidad="asistente")
    flash("MEGAN aprendió esa respuesta.", "success")
    return redirect(url_for("asistente.aprendizaje"))


@ia_bp.route("/aprendizaje/<int:entrada_id>/estado", methods=["POST"])
@login_required
@role_required("administrador")
def conocimiento_estado(entrada_id):
    entrada = AsistenteConocimiento.query.get_or_404(entrada_id)
    entrada.activo = not entrada.activo
    db.session.commit()
    flash("Respuesta activada." if entrada.activo else "Respuesta desactivada.", "info")
    return redirect(url_for("asistente.aprendizaje"))


@ia_bp.route("/aprendizaje/<int:entrada_id>/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def conocimiento_eliminar(entrada_id):
    entrada = AsistenteConocimiento.query.get_or_404(entrada_id)
    db.session.delete(entrada)
    db.session.commit()
    flash("Respuesta eliminada.", "info")
    return redirect(url_for("asistente.aprendizaje"))


@ia_bp.route("/aprendizaje/inicial", methods=["POST"])
@login_required
@role_required("administrador")
def conocimiento_inicial():
    from app.megan_inicial import cargar
    nuevas, existentes = cargar(current_user.user_id)
    if nuevas:
        registrar("megan_paquete_inicial", detalle=f"{nuevas} respuesta(s) iniciales")
        flash(f"Se cargaron {nuevas} respuesta(s) inicial(es). "
              f"{existentes} ya existían.", "success")
    else:
        flash("Las respuestas iniciales ya estaban cargadas.", "info")
    return redirect(url_for("asistente.aprendizaje"))

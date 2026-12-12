from flask import Blueprint, jsonify, request, current_app
from flask_login import login_required, current_user

from app import ia
from app.audit import registrar
from app.utils import role_required

ia_bp = Blueprint("asistente", __name__, url_prefix="/asistente")


@ia_bp.route("/estado")
@login_required
@role_required("administrador")
def estado():
    limite = int(current_app.config.get("AI_LIMITE_DIARIO", 60))
    usados = ia.usados_hoy(current_user.user_id)
    return jsonify({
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
    registrar("ia_consulta", detalle=f"[{resultado['modo']}] {pregunta}", entidad="asistente")

    return jsonify({
        "respuesta": resultado["respuesta"],
        "modo": resultado["modo"],
        "herramientas": resultado.get("herramientas", []),
        "restantes": max(0, limite - usados - 1),
    })

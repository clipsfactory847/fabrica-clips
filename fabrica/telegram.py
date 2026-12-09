"""Envía mensajes y vídeos a tu Telegram y recoge tus respuestas (Aprobar / Descartar)."""
import html
import json
from pathlib import Path

import requests

from .util import log, secreto


def _api(metodo: str) -> str:
    return f"https://api.telegram.org/bot{secreto('TELEGRAM_TOKEN')}/{metodo}"


def esc(texto) -> str:
    return html.escape(str(texto))


def mensaje(texto: str, botones: list = None) -> None:
    datos = {
        "chat_id": secreto("TELEGRAM_CHAT_ID"), "text": texto[:4000],
        "parse_mode": "HTML", "disable_web_page_preview": "true",
    }
    if botones:
        datos["reply_markup"] = json.dumps({"inline_keyboard": botones})
    try:
        r = requests.post(_api("sendMessage"), data=datos, timeout=60)
        if r.status_code != 200:
            log(f"Telegram no aceptó el mensaje: {r.text[:300]}")
    except Exception as e:  # un fallo de aviso nunca debe parar el sistema
        log(f"No se pudo avisar por Telegram: {e}")


def video(ruta: Path, pie: str) -> None:
    with open(ruta, "rb") as f:
        r = requests.post(_api("sendVideo"), data={
            "chat_id": secreto("TELEGRAM_CHAT_ID"), "caption": pie[:1000],
            "parse_mode": "HTML", "supports_streaming": "true",
            "width": 1080, "height": 1920,
        }, files={"video": (ruta.name, f, "video/mp4")}, timeout=600)
    if r.status_code != 200:
        raise RuntimeError(f"Telegram no aceptó el vídeo: {r.text[:300]}")


def _pedir_updates(estado) -> requests.Response:
    return requests.get(_api("getUpdates"), params={
        "offset": estado.datos.get("telegram_offset", 0) + 1 if estado.datos.get("telegram_offset") else None,
        "timeout": 0, "allowed_updates": json.dumps(["callback_query", "message"]),
    }, timeout=60)


def _leer_updates(estado) -> list:
    """Lee los botones pulsados. Si Telegram los está mandando a otro sitio (un 'webhook'
    puesto por otro programa), lo quita y vuelve a intentarlo. Si falla, lanza el error
    para que no pase en silencio."""
    r = _pedir_updates(estado)
    if r.status_code == 409 and "webhook" in r.text.lower():
        log("Telegram tenía un webhook activo que se comía los botones: lo quito.")
        requests.post(_api("deleteWebhook"), data={"drop_pending_updates": "false"}, timeout=30)
        r = _pedir_updates(estado)
    if r.status_code != 200:
        raise RuntimeError(f"Telegram respondió {r.status_code}: {r.text[:300]}")
    resultado = r.json().get("result", [])
    try:  # diagnóstico: ¿hay otro sitio recibiendo los botones?
        w = requests.get(_api("getWebhookInfo"), timeout=30).json().get("result", {})
        log(f"Telegram: {len(resultado)} novedades · webhook={'sí' if w.get('url') else 'no'} "
            f"· en espera={w.get('pending_update_count')} · último error={w.get('last_error_message', '-')}")
    except Exception:
        pass
    return resultado


def _avisar_fallo_lectura(estado, error: str) -> None:
    """Avisa por Telegram si no puedo leer tus botones (como mucho una vez cada 6 horas)."""
    import time
    ahora = time.time()
    ultimo = estado.datos.get("fallo_lectura_telegram", 0)
    if ahora - ultimo < 6 * 3600:
        return
    estado.datos["fallo_lectura_telegram"] = ahora
    estado.guardar()
    if "409" in error:
        texto = ("⚠️ <b>No puedo leer tus botones de Aprobar/Descartar.</b>\n"
                 "Otro programa está usando este mismo bot de Telegram a la vez. "
                 "Si has puesto el token del bot en otra web o app, quítalo de allí.")
    else:
        texto = f"⚠️ <b>No puedo leer tus botones de Aprobar/Descartar.</b>\n<code>{esc(error[:300])}</code>"
    mensaje(texto)


def botones_decision(clave: str) -> list:
    return [[
        {"text": "✅ Aprobar", "callback_data": f"ok:{clave}"[:64]},
        {"text": "❌ Descartar", "callback_data": f"no:{clave}"[:64]},
    ]]


def recoger_decisiones(estado, al_aprobar=None, al_panel=None) -> int:
    """Lee los botones que has pulsado desde la última vez, los apunta y,
    si se indica, publica los aprobados (al_aprobar devuelve el texto del resultado)."""
    try:
        updates = _leer_updates(estado)
    except Exception as e:
        log(f"No pude leer tus respuestas de Telegram: {e}")
        _avisar_fallo_lectura(estado, str(e))
        return 0
    estado.datos.pop("fallo_lectura_telegram", None)

    contador = 0
    for u in updates:
        estado.datos["telegram_offset"] = u["update_id"]
        m = u.get("message")
        if m and al_panel and str(m.get("from", {}).get("id")) == secreto("TELEGRAM_CHAT_ID"):
            texto_m = (m.get("text") or "").strip().lower()
            if texto_m.startswith(("/panel", "/estado", "panel")):
                try:
                    mensaje(al_panel())
                except Exception as e:
                    mensaje(f"No pude preparar el panel: {esc(str(e)[:200])}")
            elif texto_m.startswith(("/start", "/ayuda", "/help")):
                mensaje("👋 Soy el bot de Clipéalo.\n\nTe mando los clips para aprobar con ✅ o descartar con ❌.\n"
                        "Escribe /panel para ver el resumen. (Respondo en unos minutos.)")
            continue
        q = u.get("callback_query")
        if not q or ":" not in q.get("data", ""):
            continue
        accion, clave = q["data"].split(":", 1)
        if accion not in ("ok", "no"):
            continue
        if str(q.get("from", {}).get("id")) != secreto("TELEGRAM_CHAT_ID"):
            continue  # solo cuentan tus pulsaciones
        aprobado = accion == "ok"
        estado.marcar_clip(clave, decision="aprobado" if aprobado else "descartado")
        contador += 1
        texto = "✅ Aprobado" if aprobado else "❌ Descartado. Apuntado para mejorar."
        if aprobado and al_aprobar:
            try:
                resultado = al_aprobar(clave)
            except Exception as e:
                resultado = f"❌ No se pudo publicar: {str(e)[:300]}"
            mensaje(f"<b>Clip aprobado</b>\n{esc(resultado)}")
            if any(x in resultado for x in ("✅", "🗓", "📲")):
                texto = "✅ Aprobado y enviado a publicar"
        try:
            requests.post(_api("answerCallbackQuery"), data={"callback_query_id": q["id"], "text": texto[:190]}, timeout=30)
            if q.get("message"):
                requests.post(_api("editMessageReplyMarkup"), data={
                    "chat_id": q["message"]["chat"]["id"], "message_id": q["message"]["message_id"],
                    "reply_markup": json.dumps({"inline_keyboard": [[{"text": texto[:60], "callback_data": "hecho:0"}]]}),
                }, timeout=30)
        except Exception:
            pass
    estado.guardar()
    if contador:
        log(f"Apuntadas {contador} decisiones tuyas de Telegram.")
    return contador

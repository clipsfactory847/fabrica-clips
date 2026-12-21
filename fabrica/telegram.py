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


def _pedir_updates(offset=None, limite=100, espera=0) -> requests.Response:
    """Pide a Telegram los botones pulsados. Con reintentos por si internet falla un momento."""
    import time
    ultimo_error = None
    for intento in range(3):
        try:
            return requests.get(_api("getUpdates"), params={
                "offset": offset, "limit": limite, "timeout": espera,
                "allowed_updates": json.dumps(["callback_query", "message"]),
            }, timeout=espera + 60)
        except requests.RequestException as e:
            ultimo_error = e
            time.sleep(5 * (intento + 1))
    raise ultimo_error


class Conflicto(RuntimeError):
    """Otro programa está pidiendo los botones de este bot a la vez que nosotros."""


def _leer_updates(estado, espera=0) -> list:
    """Lee los botones pulsados que aún no he procesado.
    Importante: NO pido "a partir del número X", porque Telegram a veces reinicia la
    numeración (tras unos días sin actividad) con números más bajos, y pedir "a partir de X"
    los borraría sin leerlos. En su lugar pido todos los pendientes y me salto los ya vistos."""
    r = _pedir_updates(espera=espera)
    if r.status_code == 409 and "webhook" in r.text.lower():
        log("Telegram tenía un webhook activo que se comía los botones: lo quito.")
        requests.post(_api("deleteWebhook"), data={"drop_pending_updates": "false"}, timeout=30)
        r = _pedir_updates()
    if r.status_code == 409:
        raise Conflicto(r.text[:200])
    if r.status_code != 200:
        raise RuntimeError(f"Telegram respondió {r.status_code}: {r.text[:300]}")
    resultado = r.json().get("result", [])
    vistos = set(estado.datos.get("updates_vistos", []))
    nuevos = [u for u in resultado if u["update_id"] not in vistos]
    if resultado and not nuevos:  # ya los había leído: que Telegram los borre de su cola
        try:
            _pedir_updates(offset=max(u["update_id"] for u in resultado) + 1, limite=1)
        except Exception:
            pass
    if nuevos:
        log(f"Telegram: {len(nuevos)} pulsaciones nuevas.")
    return nuevos


def _confirmar_leidos(estado, updates: list) -> None:
    """Apunta los botones ya procesados y le dice a Telegram que los borre de su cola."""
    if not updates:
        return
    vistos = estado.datos.get("updates_vistos", []) + [u["update_id"] for u in updates]
    estado.datos["updates_vistos"] = vistos[-500:]
    estado.datos["telegram_offset"] = max(u["update_id"] for u in updates)
    try:
        _pedir_updates(offset=estado.datos["telegram_offset"] + 1, limite=1)
    except Exception as e:
        log(f"No pude confirmar a Telegram los botones leídos (no pasa nada, no se repetirán): {e}")


def _avisar_fallo_lectura(estado, error: str) -> None:
    """Avisa por Telegram si no puedo leer tus botones (como mucho una vez cada 6 horas)."""
    import time
    fallos = estado.datos.get("fallos_seguidos_telegram", 0) + 1
    estado.datos["fallos_seguidos_telegram"] = fallos
    estado.guardar()
    if fallos < 3:  # un corte de internet suelto no merece aviso: lo reintento en 10 minutos
        return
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


def recoger_decisiones(estado, al_aprobar=None, al_panel=None, espera=0, resolver=None) -> int:
    """Lee los botones que has pulsado desde la última vez, los apunta y,
    si se indica, publica los aprobados (al_aprobar devuelve el texto del resultado)."""
    try:
        updates = _leer_updates(estado, espera)
    except Conflicto as e:
        estado.datos["conflictos_telegram"] = estado.datos.get("conflictos_telegram", 0) + 1
        log(f"⚠️ Otro programa está leyendo los botones de este bot a la vez: {e}")
        return 0
    except Exception as e:
        log(f"No pude leer tus respuestas de Telegram: {e}")
        _avisar_fallo_lectura(estado, str(e))
        return 0
    estado.datos.pop("fallo_lectura_telegram", None)
    estado.datos.pop("fallos_seguidos_telegram", None)

    contador = 0
    for u in updates:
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
        if resolver:  # el botón solo guarda 61 letras: recuperamos el nombre completo del clip
            clave = resolver(clave)
        if str(q.get("from", {}).get("id")) != secreto("TELEGRAM_CHAT_ID"):
            continue  # solo cuentan tus pulsaciones
        aprobado = accion == "ok"
        estado.marcar_clip(clave, decision="aprobado" if aprobado else "descartado")
        contador += 1
        texto = "✅ Aprobado" if aprobado else "❌ Descartado. Apuntado para mejorar."
        if aprobado and al_aprobar:
            try:
                resultado = al_aprobar(clave, (q.get("message") or {}).get("text", ""))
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
    _confirmar_leidos(estado, updates)
    estado.guardar()
    if contador:
        log(f"Apuntadas {contador} decisiones tuyas de Telegram.")
    return contador

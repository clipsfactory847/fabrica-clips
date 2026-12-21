"""PuraMagIA · vídeo diario "canciones que pegan diferente" en 3D.

Tres pasos (cada uno es una parte del flujo de GitHub):
  preparar  -> la IA elige 6 canciones famosas, se descargan los trozos, se buscan los golpes
               de cada canción y se escribe el plan de la escena 3D.
  (render)  -> varias máquinas a la vez dibujan los fotogramas con Blender (canal2/bola3d.py).
  montar    -> se juntan fotogramas + música, se ponen los nombres de las canciones, y se
               programa en YouTube, TikTok e Instagram (Buffer) y se manda a Telegram.
"""
import json
import math
import os
import random
import sys
import wave
from datetime import datetime
from pathlib import Path

import numpy as np
import yaml

from canal2 import crear
from fabrica import publicar, telegram
from fabrica.util import log

CARPETA = crear.RAIZ / "trabajo_canal2"
FPS = 24
COLORES = [  # color del suelo de cada canción (como en los vídeos de referencia)
    (0.42, 0.33, 0.42), (0.30, 0.38, 0.47), (0.22, 0.42, 0.44), (0.36, 0.52, 0.42),
    (0.42, 0.37, 0.28), (0.26, 0.33, 0.48), (0.48, 0.34, 0.37), (0.33, 0.30, 0.45),
]


# ----------------------------------------------------------------------
#  GOLPES DE CADA CANCIÓN
# ----------------------------------------------------------------------
def leer_wav(ruta: Path):
    with wave.open(str(ruta)) as w:
        sr, n, ch = w.getframerate(), w.getnframes(), w.getnchannels()
        x = np.frombuffer(w.readframes(n), dtype=np.int16).astype(np.float32)
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return x / 32768.0, sr


def golpes(ruta: Path, minimo: float = 0.4, maximo: float = 0.9) -> list:
    """Momentos fuertes (bombo, palmas, cambios) de un trozo de canción, uno cada 0,4-0,9 s."""
    x, sr = leer_wav(ruta)
    hop, ventana = 512, 1024
    if len(x) < ventana * 4:
        return []
    marcos = np.lib.stride_tricks.sliding_window_view(x, ventana)[::hop] * np.hanning(ventana)
    espectro = np.abs(np.fft.rfft(marcos, axis=1))
    flujo = np.maximum(0, np.diff(np.log1p(espectro), axis=0)).sum(axis=1)
    flujo = (flujo - flujo.mean()) / (flujo.std() + 1e-9)
    t = (np.arange(len(flujo)) + 1) * hop / sr
    picos = [i for i in range(1, len(flujo) - 1)
             if flujo[i] > flujo[i - 1] and flujo[i] >= flujo[i + 1] and flujo[i] > 0.5]
    elegidos, fuerza = [], []
    for i in picos:
        if elegidos and t[i] - elegidos[-1] < minimo:
            if flujo[i] > fuerza[-1]:
                elegidos[-1], fuerza[-1] = t[i], flujo[i]
            continue
        elegidos.append(t[i])
        fuerza.append(flujo[i])
    final, prev, fin = [], 0.0, len(x) / sr
    for g in elegidos + [fin]:
        while g - prev > maximo:  # sin huecos largos: la bola nunca se para
            prev += maximo * 0.7
            if g - prev > minimo * 0.8:
                final.append(round(prev, 3))
        if g < fin - 0.15:
            final.append(round(g, 3))
        prev = g
    return final


# ----------------------------------------------------------------------
#  PASO 1: PREPARAR
# ----------------------------------------------------------------------
def elegir_canciones(cfg: dict, estado: dict) -> dict:
    n = int(cfg["canciones3d"].get("numero", 6))
    temas = "; ".join(estado["temas"][-40:]) or "ninguno"
    prompt = f"""Eres el creador de un canal viral de Shorts tipo "Songs That Hit Different 😭" para público
hispanohablante (España y Latinoamérica). En el vídeo solo suenan trozos de canciones MUY famosas, una tras otra.

Elige un TEMA nuevo (p. ej. "nostalgia 2016", "reggaeton antiguo", "canciones de tu adolescencia",
"himnos del verano", "canciones tristes que todos nos sabemos", "éxitos en inglés de los 2010"...)
y {n + 5} canciones MUY conocidas que encajen, de artistas distintos. Que sean canciones que casi todo el
mundo reconozca en 2 segundos SOLO por la melodía del estribillo (melodías cantadas muy pegadizas),
porque en el vídeo se tocarán con un piano, nota a nota, sin letra. Ordénalas para que la mejor quede al final.
NO repitas estos temas: {temas}

Responde SOLO con JSON:
{{"tema": "tema en 2-6 palabras",
  "titulo": "título de máx 60 caracteres con 1 emoji, p. ej. 'Canciones que pegan diferente 😭 Edición Nostalgia'",
  "descripcion": "1-2 frases que inviten a comentar cuál es su favorita",
  "hashtags": ["#musica", "... 5-7 hashtags"],
  "canciones": [{{"cancion": "título", "artista": "artista"}}]}}"""
    datos = crear._pedir_ia(prompt)
    if len(datos.get("canciones", [])) < n:
        raise RuntimeError("La IA no devolvió suficientes canciones")
    return datos


def preparar() -> int:
    cfg = yaml.safe_load(crear.CONFIG.read_text(encoding="utf-8"))
    estado = crear.cargar_estado()
    hoy = datetime.now(crear.MADRID).strftime("%Y-%m-%d")
    salida_gh = os.environ.get("GITHUB_OUTPUT")

    def salida(clave, valor):
        if salida_gh:
            with open(salida_gh, "a") as f:
                f.write(f"{clave}={valor}\n")

    if estado.get("ultimo_dia") == hoy and os.environ.get("FORZAR") != "1":
        log("El vídeo de hoy ya está hecho.")
        salida("hacer", "0")
        return 0
    c3 = cfg["canciones3d"]
    n, seg = int(c3.get("numero", 6)), float(c3.get("segundos_por_cancion", 7.5))
    carpeta = CARPETA / "plan"
    carpeta.mkdir(parents=True, exist_ok=True)
    g = elegir_canciones(cfg, estado)
    log(f"Tema: {g.get('tema')}")
    ya = set(estado["canciones"])
    elegidas, segmentos, todas_notas, golpes_tot = [], [], [], []
    colores = random.sample(COLORES, len(COLORES))
    from canal2 import melodia
    for c in g["canciones"]:
        d = crear.buscar_cancion(c["cancion"], c.get("artista", ""))
        if not d or d["id"] in ya or d["id"] in {e["id"] for e in elegidas}:
            continue
        mp3 = carpeta / f"c{len(elegidas)}.mp3"
        if not crear.descargar(d["preview"], mp3, intentos=3, espera=60):
            continue
        try:
            voz, resto = melodia.separar_voz(mp3, carpeta / "sep")
            notas = melodia.notas_de_voz(voz)
            c_resto, cps = melodia.croma(resto)
            tonica, modo = melodia.tonalidad(c_resto)
            pcs = melodia.escala(tonica, modo)
            notas = melodia.a_escala(notas, pcs)
        except Exception as e:
            log(f"  No pude sacar la melodía de {d['titulo']}: {e}")
            continue
        ini = melodia.mejor_ventana(notas, seg, crear.duracion(mp3))
        trozo = [(a - ini, dd, m) for a, dd, m in notas if ini + 0.1 <= a < ini + seg - 0.3]
        if len(trozo) < 10:
            log(f"  {d['titulo']}: melodía poco clara ({len(trozo)} notas), la salto.")
            continue
        trozo = melodia.ajustar_octava(trozo)
        i = len(elegidas)
        t0 = i * seg
        todas_notas += [(t0 + a, dd, m, 100) for a, dd, m in trozo]
        ultimo, toques = -1.0, []
        for a, _, _ in trozo:  # cada nota es un toque (si van muy seguidas, un solo toque)
            if a - ultimo >= 0.14:
                toques.append(a)
                ultimo = a
        golpes_tot += [round(t0 + a, 3) for a in toques]
        if c3.get("acordes", True):
            todas_notas += [(t0 + a, dd, m, v) for a, dd, m, v in
                            melodia.acordes(toques, c_resto, cps, ini, pcs, tonica)]
        segmentos.append({"cancion": d["titulo"], "artista": d["artista"], "inicio": t0, "fin": t0 + seg,
                          "color": colores[i % len(colores)]})
        elegidas.append(d)
        log(f"  {len(elegidas)}. {d['titulo']} - {d['artista']} ({len(trozo)} notas)")
        if len(elegidas) == n:
            break
    if len(elegidas) < 4:
        raise RuntimeError("No encontré suficientes canciones con melodía clara")
    todos = golpes_tot
    melodia.sintetizar(todas_notas, len(elegidas) * seg, carpeta / "audio.wav",
                       int(c3.get("instrumento", 0)))
    duracion = len(elegidas) * seg
    plan = {"semilla": random.randint(1, 10 ** 6), "duracion": duracion, "golpes": todos,
            "segmentos": segmentos, "sol": random.choice([-35, -30, -145, -150]),
            "inclinacion": random.choice([16, 18, 20])}
    (carpeta / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    info = {"titulo": g["titulo"], "descripcion": g.get("descripcion", ""), "hashtags": g.get("hashtags", []),
            "tema": g.get("tema", g["titulo"]), "canciones": [c["id"] for c in elegidas],
            "lista": [f"{c['titulo']} - {c['artista']}" for c in elegidas], "fecha": hoy}
    (carpeta / "info.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    import shutil
    shutil.rmtree(carpeta / "sep", ignore_errors=True)
    for f in carpeta.glob("*.mp3"):
        f.unlink()
    for f in carpeta.glob("c*.wav"):
        f.unlink()
    total = int(math.ceil(duracion * FPS)) + 1
    log(f"Plan listo: {len(elegidas)} canciones, {len(todos)} golpes, {total} fotogramas.")
    salida("hacer", "1")
    salida("frames", str(total))
    return 0


# ----------------------------------------------------------------------
#  PASO 3: MONTAR Y PUBLICAR
# ----------------------------------------------------------------------
def subtitulos(plan: dict, ruta: Path) -> None:
    """Solo el nombre de cada canción, pequeño y limpio, arriba."""
    lineas = [crear.CABECERA_ASS.replace(
        "Style: Cancion,DejaVu Sans,74", "Style: Cancion,DejaVu Sans,64")]
    total = len(plan["segmentos"])
    for k, s in enumerate(plan["segmentos"]):
        texto = r"{\fs40\c&H00F0C060&}" + f"{k + 1}/{total}" + r"{\fs64\c&H00FFFFFF&}  " + crear.ass_texto(s["cancion"])
        lineas.append(f"Dialogue: 1,{crear.ass_tiempo(s['inicio'] + 0.1)},{crear.ass_tiempo(s['fin'] - 0.05)},"
                      r"Cancion,,0,0,0,,{\pos(540,330)\fad(180,120)}" + texto + "\n")
    ruta.write_text("".join(lineas), encoding="utf-8")


def montar() -> int:
    cfg = yaml.safe_load(crear.CONFIG.read_text(encoding="utf-8"))
    carpeta = CARPETA / "plan"
    plan = json.loads((carpeta / "plan.json").read_text(encoding="utf-8"))
    info = json.loads((carpeta / "info.json").read_text(encoding="utf-8"))
    fotos = sorted((CARPETA / "frames").rglob("f_*.jpg"))
    if len(fotos) < plan["duracion"] * FPS * 0.95:
        raise RuntimeError(f"Faltan fotogramas: solo hay {len(fotos)}")
    unidos = CARPETA / "todos"
    unidos.mkdir(exist_ok=True)
    for f in fotos:  # todos en una carpeta con su número
        destino = unidos / f.name
        if not destino.exists():
            f.rename(destino)
    subs = CARPETA / "subs.ass"
    subtitulos(plan, subs)
    final = CARPETA / "final.mp4"
    crear.ff("-framerate", str(FPS), "-start_number", "1", "-i", str(unidos / "f_%04d.jpg"),
             "-i", str(carpeta / "audio.wav"),
             "-vf", f"scale=1080:1920:flags=lanczos,unsharp=5:5:0.4,ass={subs},format=yuv420p",
             "-map", "0:v", "-map", "1:a", "-t", f"{plan['duracion']:.2f}", "-r", str(FPS),
             "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-c:a", "aac", "-b:a", "192k",
             "-movflags", "+faststart", str(final))
    log(f"Vídeo montado: {crear.duracion(final):.1f} s")
    info["ruta"] = final
    info["video_url"] = publicar.alojar_video(final, f"canal2-{info['fecha']}-{random.randint(100, 999)}")
    prueba = os.environ.get("PRUEBA", "") == "1"
    lineas = (["🧪 Vídeo de PRUEBA: no se ha programado en ninguna red."] if prueba
              else crear.publicar_todo(info, cfg))
    for l in lineas:
        log(l)
    estado = crear.cargar_estado()
    if not prueba:
        estado["ultimo_dia"] = info["fecha"]
    estado["temas"].append(info["tema"])
    estado["canciones"] += info["canciones"]
    estado["publicados"].append({"fecha": info["fecha"], "estilo": "canciones3d", "titulo": info["titulo"],
                                 "prueba": prueba, "programado": any(l.startswith("🗓") for l in lineas)})
    crear.guardar_estado(estado)
    pie = (f"📢 <b>{telegram.esc(cfg.get('nombre', 'PuraMagIA'))}</b> · vídeo de hoy\n"
           f"<b>{telegram.esc(info['titulo'])}</b>\n🎵 " + telegram.esc("\n🎵 ".join(info["lista"])) +
           "\n\n" + "\n".join(telegram.esc(l) for l in lineas))
    try:
        telegram.video(final, pie)
    except Exception as e:
        log(f"No pude mandar el vídeo a Telegram ({e})")
        telegram.mensaje(pie)
    return 0


def avisar_fallo(paso: str) -> None:
    telegram.mensaje(f"⚠️ <b>PuraMagIA</b>: hoy ha fallado el paso «{paso}» del vídeo diario. "
                     "Lo reintento en la siguiente ejecución.")


if __name__ == "__main__":
    paso = sys.argv[1] if len(sys.argv) > 1 else "preparar"
    try:
        raise SystemExit(preparar() if paso == "preparar" else montar() if paso == "montar" else avisar_fallo(paso))
    except SystemExit:
        raise
    except Exception as e:  # el aviso por Telegram lo manda el paso "aviso" del flujo de GitHub
        log(f"Error en el paso {paso}: {e}")
        raise

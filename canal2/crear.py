"""CANAL 2: crea desde cero un vídeo vertical al día y lo deja programado en Buffer.

Se turnan dos estilos:
  - motivacion: historia corta con voz (castellano), dibujos hechos con IA y subtítulos grandes.
  - canciones:  "Canciones que pegan diferente": 4 trozos de canciones famosas con un dibujo cada una.

Todo gratis: el guion lo escribe Gemini (o Groq si Gemini falla), la voz es de Microsoft Edge,
los dibujos son de Pollinations y los trozos de canciones son los avances de 30 s de Deezer.
"""
import asyncio
import json
import random
import re
import subprocess
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
import yaml

from fabrica import ia, publicar, telegram
from fabrica.util import log

RAIZ = Path(__file__).resolve().parent.parent
CONFIG = Path(__file__).resolve().parent / "config.yaml"
ESTADO = RAIZ / "estado" / "canal2.json"
TRABAJO = RAIZ / "trabajo_canal2"
MADRID = ZoneInfo("Europe/Madrid")
ANCHO, ALTO, FPS = 1080, 1920, 30
FUENTE = "DejaVu Sans"


# ----------------------------------------------------------------------
#  ESTADO (qué se ha publicado ya, para no repetir)
# ----------------------------------------------------------------------
def cargar_estado() -> dict:
    if ESTADO.exists():
        return json.loads(ESTADO.read_text(encoding="utf-8"))
    return {"publicados": [], "temas": [], "canciones": [], "ultimo_dia": ""}


def guardar_estado(e: dict) -> None:
    e["publicados"] = e["publicados"][-200:]
    e["temas"] = e["temas"][-120:]
    e["canciones"] = e["canciones"][-400:]
    ESTADO.write_text(json.dumps(e, ensure_ascii=False, indent=1), encoding="utf-8")


# ----------------------------------------------------------------------
#  UTILIDADES
# ----------------------------------------------------------------------
def ff(*args: str) -> None:
    r = subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg falló: {r.stderr[-800:]}")


def duracion(ruta: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=nw=1:nk=1", str(ruta)], capture_output=True, text=True)
    return float(r.stdout.strip() or 0)


def descargar(url: str, ruta: Path, tipo: str = "", intentos: int = 3, espera: int = 120) -> bool:
    for i in range(intentos):
        try:
            r = requests.get(url, timeout=espera, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code == 200 and len(r.content) > 5000 and \
                    (not tipo or tipo in r.headers.get("content-type", "")):
                ruta.write_bytes(r.content)
                return True
            log(f"  Descarga no válida ({r.status_code}): {r.text[:160] if 'json' in r.headers.get('content-type', '') else ''}")
        except Exception as e:
            log(f"  Fallo descargando ({e}): {url[:90]}")
        time.sleep(5 * (i + 1))
    return False


def ass_tiempo(s: float) -> str:
    s = max(0.0, s)
    return f"{int(s // 3600)}:{int(s % 3600 // 60):02d}:{s % 60:05.2f}"


def ass_texto(t: str) -> str:
    return t.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def quitar_emojis(t: str) -> str:
    return re.sub(r"[^\w\s¿?¡!.,:;'\"()\-#&áéíóúÁÉÍÓÚñÑüÜ]", "", t).strip()


# ----------------------------------------------------------------------
#  DIBUJOS (Pollinations, gratis y sin clave)
# ----------------------------------------------------------------------
_ULTIMA_PETICION = [0.0]
_DIBUJOS_BUENOS = []


def dibujo(descripcion: str, estilo: str, ruta: Path, semilla: int) -> bool:
    """Pide el dibujo a Pollinations (gratis). Sin cuenta solo deja 1 dibujo cada ~15 s, así que
    esperamos entre dibujos y probamos varios modelos. Si aun así falla, reutilizamos otro dibujo
    del mismo vídeo (mejor que un fondo liso)."""
    prompt = urllib.parse.quote(f"{descripcion}, {estilo}"[:900])
    base = (f"https://image.pollinations.ai/prompt/{prompt}?width={ANCHO}&height={ALTO}"
            f"&nologo=true&seed={semilla}&referrer=puramagia")
    for extra in ("&model=flux", "", "&model=turbo", "&model=flux"):
        espera = 17 - (time.time() - _ULTIMA_PETICION[0])
        if espera > 0:
            time.sleep(espera)
        _ULTIMA_PETICION[0] = time.time()
        if descargar(base + extra, ruta, tipo="image", intentos=1, espera=180):
            _DIBUJOS_BUENOS.append(ruta)
            return True
    return False


def dibujos(descripciones: list, estilo: str, carpeta: Path) -> list:
    """Crea todos los dibujos del vídeo. Los que fallen se rellenan con otro dibujo bueno del vídeo."""
    semilla = random.randint(1, 10 ** 6)
    rutas, fallidos = [], []
    for i, d in enumerate(descripciones):
        r = carpeta / f"img{i}.jpg"
        if not dibujo(d, estilo, r, semilla + i):
            fallidos.append(r)
        rutas.append(r)
    log(f"  Dibujos: {len(rutas) - len(fallidos)} de {len(rutas)} creados con IA.")
    for k, r in enumerate(fallidos):
        if _DIBUJOS_BUENOS:
            r.write_bytes(_DIBUJOS_BUENOS[k % len(_DIBUJOS_BUENOS)].read_bytes())
        else:
            fondo_color(r)
    return rutas


def fondo_color(ruta: Path) -> None:
    colores = random.choice([("0x0f2027", "0x2c5364"), ("0x232526", "0x414345"),
                             ("0x1d2b64", "0xf8cdda"), ("0x141e30", "0x243b55")])
    ff("-f", "lavfi", "-i", f"gradients=s={ANCHO}x{ALTO}:c0={colores[0]}:c1={colores[1]}:speed=0.0001",
       "-frames:v", "1", str(ruta))


def escena_movimiento(imagen: Path, segundos: float, ruta: Path, n: int) -> None:
    """Convierte un dibujo en un trozo de vídeo con un zoom lento (efecto 'cinematográfico')."""
    frames = max(1, int(round(segundos * FPS)))
    if n % 2 == 0:   # acercar
        z = f"1+0.12*on/{frames}"
    else:            # alejar
        z = f"1.12-0.12*on/{frames}"
    ff("-loop", "1", "-i", str(imagen), "-t", f"{segundos:.3f}",
       "-vf", (f"scale={ANCHO * 2}:{ALTO * 2}:force_original_aspect_ratio=increase,"
               f"crop={ANCHO * 2}:{ALTO * 2},"
               f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={ANCHO}x{ALTO}:fps={FPS},"
               "eq=brightness=-0.04:saturation=1.08,vignette=PI/5,format=yuv420p"),
       "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-an", str(ruta))


def unir_videos(trozos: list, ruta: Path) -> None:
    lista = ruta.with_suffix(".txt")
    lista.write_text("".join(f"file '{t.resolve()}'\n" for t in trozos))
    ff("-f", "concat", "-safe", "0", "-i", str(lista), "-c", "copy", str(ruta))


# ----------------------------------------------------------------------
#  CANCIONES (avances de 30 s de Deezer)
# ----------------------------------------------------------------------
def _normal(t: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", t.lower())
    return "".join(c for c in t if c.isalnum())


def buscar_cancion(cancion: str, artista: str = "") -> dict:
    """Busca la canción ORIGINAL (del artista pedido, no versiones ni remixes) y su avance de 30 s."""
    consultas = [f'artist:"{artista}" track:"{cancion}"', f"{artista} {cancion}"] if artista else [cancion]
    malas = ("karaoke", "cover", "remix", "instrumental", "tribute", "version", "versión", "8d", "slowed",
             "sped up", "lullaby", "piano")
    for q in consultas:
        try:
            r = requests.get("https://api.deezer.com/search", params={"q": q, "limit": 15}, timeout=30)
            buenas = []
            for d in r.json().get("data", []):
                titulo = (d.get("title") or "").lower()
                if not d.get("preview") or any(m in titulo for m in malas):
                    continue
                if artista and _normal(artista.split(",")[0].split(" feat")[0])[:8] not in _normal(d["artist"]["name"]):
                    continue
                buenas.append(d)
            if buenas:
                d = max(buenas, key=lambda d: d.get("rank", 0))
                return {"id": d["id"], "titulo": d["title_short"] or d["title"],
                        "artista": d["artist"]["name"], "preview": d["preview"]}
        except Exception as e:
            log(f"  Deezer falló ({e})")
    # plan B: avances de 30 s de iTunes (Apple), también gratis
    try:
        r = requests.get("https://itunes.apple.com/search",
                         params={"term": f"{artista} {cancion}".strip(), "entity": "song", "limit": 5}, timeout=30)
        for d in r.json().get("results", []):
            if d.get("previewUrl"):
                return {"id": f"it{d['trackId']}", "titulo": d["trackName"], "artista": d["artistName"],
                        "preview": d["previewUrl"]}
    except Exception as e:
        log(f"  iTunes falló ({e})")
    return {}


# ----------------------------------------------------------------------
#  VOZ (Microsoft Edge, gratis)
# ----------------------------------------------------------------------
async def _voz(texto: str, ruta: Path, voz: str, velocidad: str) -> list:
    import edge_tts
    try:
        com = edge_tts.Communicate(texto, voz, rate=velocidad, boundary="WordBoundary")
    except TypeError:  # versiones antiguas
        com = edge_tts.Communicate(texto, voz, rate=velocidad)
    palabras = []
    with open(ruta, "wb") as f:
        async for trozo in com.stream():
            if trozo["type"] == "audio":
                f.write(trozo["data"])
            elif trozo["type"] == "WordBoundary":
                palabras.append((trozo["offset"] / 1e7, (trozo["offset"] + trozo["duration"]) / 1e7, trozo["text"]))
    return palabras


def voz(texto: str, ruta: Path, cfg: dict) -> list:
    for i in range(3):
        try:
            palabras = asyncio.run(_voz(texto, ruta, cfg.get("voz", "es-ES-AlvaroNeural"),
                                        cfg.get("velocidad_voz", "+0%")))
            if ruta.exists() and ruta.stat().st_size > 2000:
                if not palabras:  # sin tiempos: repartimos las palabras a partes iguales
                    d, ws = duracion(ruta), texto.split()
                    palabras = [(d * k / len(ws), d * (k + 1) / len(ws), w) for k, w in enumerate(ws)]
                return palabras
        except Exception as e:
            log(f"  La voz falló ({e}), reintento…")
            time.sleep(5)
    raise RuntimeError("No pude generar la voz")


# ----------------------------------------------------------------------
#  SUBTÍTULOS
# ----------------------------------------------------------------------
CABECERA_ASS = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {ANCHO}
PlayResY: {ALTO}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,{FUENTE},84,&H00FFFFFF,&H0000E5FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,6,3,5,70,70,0,1
Style: Cabecera,{FUENTE},58,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,5,2,8,60,60,170,1
Style: Numero,{FUENTE},150,&H0000E5FF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,3,5,60,60,0,1
Style: Cancion,{FUENTE},74,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,6,3,5,60,60,0,1
Style: Artista,{FUENTE},54,&H00D8D8D8,&H00FFFFFF,&H00000000,&H64000000,0,0,0,0,100,100,0,0,1,4,2,5,60,60,0,1
Style: Pie,{FUENTE},50,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,4,2,2,60,60,230,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def subtitulos_palabras(palabras: list, ruta: Path, por_grupo: int = 3) -> None:
    """Subtítulos grandes de 2-3 palabras en el centro, con la palabra que suena en amarillo."""
    lineas = [CABECERA_ASS]
    grupos = [palabras[i:i + por_grupo] for i in range(0, len(palabras), por_grupo)]
    for k, g in enumerate(grupos):
        fin_grupo = grupos[k + 1][0][0] if k + 1 < len(grupos) else g[-1][1] + 0.4
        for j, (ini, fin, _) in enumerate(g):
            fin_pal = g[j + 1][0] if j + 1 < len(g) else fin_grupo
            texto = " ".join(
                (r"{\c&H0000E5FF&}" + ass_texto(w).upper() + r"{\c&H00FFFFFF&}") if m == j else ass_texto(w).upper()
                for m, (_, _, w) in enumerate(g))
            lineas.append(f"Dialogue: 0,{ass_tiempo(ini)},{ass_tiempo(fin_pal)},Sub,,0,0,0,,"
                          r"{\pos(540,1180)}" + texto + "\n")
    ruta.write_text("".join(lineas), encoding="utf-8")


# ----------------------------------------------------------------------
#  GUIONES CON IA
# ----------------------------------------------------------------------
def guion_motivacion(cfg: dict, estado: dict) -> dict:
    n = int(cfg["motivacion"].get("escenas", 7))
    usados = "; ".join(estado["temas"][-40:]) or "ninguno"
    prompt = f"""Eres guionista de un canal viral de YouTube Shorts / TikTok de vídeos animados de motivación,
al estilo de "Simply Animated" o "Better Ideas": historias cortas que enganchan desde el primer segundo,
con una enseñanza potente sobre la vida, la disciplina, el miedo, el éxito, el amor propio, el tiempo, etc.

Escribe UN guion NUEVO en español de España (tú, natural, frases cortas y con fuerza).
- {n} escenas. Cada escena: 1 o 2 frases cortas (entre 10 y 20 palabras en total por escena).
- Escena 1: gancho brutal (una pregunta o una afirmación que sorprenda). Nada de "hola" ni presentaciones.
- Mejor si es una mini historia con un personaje (un chico, una anciana, un lobo, un monje...) y un giro final.
- Última escena: la lección en una frase memorable + una llamada suave tipo "Guárdalo para cuando lo necesites."
- Total entre 95 y 125 palabras.
- Para cada escena, describe en INGLÉS el dibujo que la acompaña (personaje, acción, lugar, luz), coherente
  con la historia y siempre el mismo personaje descrito igual.
- NO repitas estos temas ya usados: {usados}

Responde SOLO con JSON:
{{"tema": "tema en 3-6 palabras",
  "titulo": "título para YouTube de máx 60 caracteres, con 1 emoji, que dé curiosidad",
  "descripcion": "1-2 frases para la descripción",
  "hashtags": ["#motivacion", "... 5-7 hashtags en español"],
  "escenas": [{{"texto": "narración", "imagen": "english scene description"}}]}}"""
    datos = _pedir_ia(prompt)
    if len(datos.get("escenas", [])) < 3:
        raise RuntimeError("La IA no devolvió un guion válido")
    return datos


def guion_canciones(cfg: dict, estado: dict) -> dict:
    n = int(cfg["canciones"].get("numero", 4))
    usados_temas = "; ".join(estado["temas"][-40:]) or "ninguno"
    prompt = f"""Eres el creador de un canal viral de Shorts tipo "Songs That Hit Different 😭 Which One Hits The Hardest?",
pero para público hispanohablante de España y Latinoamérica.

Elige un TEMA nuevo para el vídeo (p. ej. "canciones de 2016 que pegan diferente", "reggaeton antiguo que
te da nostalgia", "canciones para llorar a las 3 AM", "himnos de tu adolescencia", "canciones en inglés que
todos cantamos sin saber inglés"...) y {n + 4} canciones MUY famosas que encajen (mezcla de español e inglés si
encaja con el tema). Ordénalas de menos a más impacto (la mejor al final).
Para cada canción describe en INGLÉS un dibujo estético que transmita su sentimiento (sin texto ni letras,
sin caras de personas famosas).
NO repitas estos temas: {usados_temas}

Responde SOLO con JSON:
{{"tema": "tema en 3-8 palabras",
  "titulo": "título de máx 60 caracteres, con emoji, tipo 'Canciones que pegan diferente 😭 ¿Cuál pega más?'",
  "cabecera": "texto corto en MAYÚSCULAS para arriba del vídeo (máx 32 caracteres)",
  "descripcion": "1-2 frases que inviten a comentar",
  "hashtags": ["#musica", "... 5-7 hashtags"],
  "canciones": [{{"cancion": "título", "artista": "artista", "imagen": "english aesthetic scene"}}]}}"""
    datos = _pedir_ia(prompt)
    if len(datos.get("canciones", [])) < n:
        raise RuntimeError("La IA no devolvió suficientes canciones")
    return datos


def _pedir_ia(prompt: str) -> dict:
    try:
        return ia._llamar_gemini(prompt)
    except Exception as e:
        log(f"Gemini no respondió ({e}); uso Groq.")
        return ia._llamar_groq(prompt)


# ----------------------------------------------------------------------
#  CREAR LOS VÍDEOS
# ----------------------------------------------------------------------
def crear_motivacion(cfg: dict, estado: dict, carpeta: Path) -> dict:
    g = guion_motivacion(cfg, estado)
    log(f"Guion: {g.get('titulo')} · tema: {g.get('tema')}")
    imagenes = dibujos([e["imagen"] for e in g["escenas"]], cfg["motivacion"]["estilo_dibujo"], carpeta)
    trozos, audios, palabras, t = [], [], [], 0.0
    for i, esc in enumerate(g["escenas"]):
        audio = carpeta / f"voz{i}.mp3"
        pals = voz(esc["texto"], audio, cfg)
        d = duracion(audio) + 0.35
        palabras += [(a + t, b + t, w) for a, b, w in pals]
        vid = carpeta / f"esc{i}.mp4"
        escena_movimiento(imagenes[i], d, vid, i)
        # cada trozo de voz con su silencio final, para que todo cuadre
        audio_pad = carpeta / f"vozp{i}.wav"
        ff("-i", str(audio), "-af", "apad", "-t", f"{d:.3f}", "-ar", "44100", "-ac", "2", str(audio_pad))
        trozos.append(vid)
        audios.append(audio_pad)
        t += d
        log(f"  Escena {i + 1}/{len(g['escenas'])} lista ({d:.1f} s)")
    video = carpeta / "video.mp4"
    unir_videos(trozos, video)
    voz_total = carpeta / "voz.wav"
    lista = carpeta / "voz.txt"
    lista.write_text("".join(f"file '{a.resolve()}'\n" for a in audios))
    ff("-f", "concat", "-safe", "0", "-i", str(lista), "-c", "copy", str(voz_total))
    # música de fondo (trozo de una canción instrumental famosa, muy bajita)
    musica = None
    for nombre in random.sample(cfg["motivacion"]["musica_fondo"], len(cfg["motivacion"]["musica_fondo"])):
        c = buscar_cancion(nombre)
        if c and descargar(c["preview"], carpeta / "musica.mp3", intentos=2, espera=60):
            musica = carpeta / "musica.mp3"
            log(f"  Música de fondo: {c['titulo']} - {c['artista']}")
            break
    subs = carpeta / "subs.ass"
    subtitulos_palabras(palabras, subs)
    final = carpeta / "final.mp4"
    filtro_audio = "[1:a]volume=1.0[v]"
    entradas = ["-i", str(video), "-i", str(voz_total)]
    if musica:
        entradas += ["-stream_loop", "-1", "-i", str(musica)]
        filtro_audio = (f"[2:a]volume=0.13,afade=t=in:d=1,afade=t=out:st={max(0, t - 2):.2f}:d=2[m];"
                        "[1:a][m]amix=inputs=2:duration=first:normalize=0[v]")
    ff(*entradas, "-filter_complex", f"[0:v]ass={subs}[vid];{filtro_audio}",
       "-map", "[vid]", "-map", "[v]", "-t", f"{t:.2f}", "-c:v", "libx264", "-preset", "medium",
       "-crf", "20", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(final))
    return {"ruta": final, "titulo": g["titulo"], "descripcion": g.get("descripcion", ""),
            "hashtags": g.get("hashtags", []), "tema": g.get("tema", g["titulo"]), "canciones": []}


def crear_canciones(cfg: dict, estado: dict, carpeta: Path) -> dict:
    cc = cfg["canciones"]
    n, seg = int(cc.get("numero", 4)), float(cc.get("segundos_por_cancion", 7))
    g = guion_canciones(cfg, estado)
    log(f"Tema: {g.get('tema')}")
    ya = set(estado["canciones"])
    elegidas = []
    for c in g["canciones"]:
        d = buscar_cancion(c["cancion"], c.get("artista", ""))
        if d and d["id"] not in ya and d["id"] not in {e["id"] for e in elegidas}:
            d["imagen"] = c.get("imagen", "aesthetic night city")
            elegidas.append(d)
            log(f"  Canción: {d['titulo']} - {d['artista']}")
        if len(elegidas) == n:
            break
    if len(elegidas) < 3:
        raise RuntimeError("No encontré suficientes canciones en Deezer")
    imagenes = dibujos([c["imagen"] for c in elegidas], cc["estilo_dibujo"], carpeta)
    trozos, audios = [], []
    eventos = []
    total = len(elegidas) * seg
    cabecera = ass_texto(quitar_emojis(g.get("cabecera") or "CANCIONES QUE PEGAN DIFERENTE")).upper()
    for i, c in enumerate(elegidas):
        vid = carpeta / f"esc{i}.mp4"
        escena_movimiento(imagenes[i], seg, vid, i)
        mp3, wav = carpeta / f"c{i}.mp3", carpeta / f"c{i}.wav"
        if not descargar(c["preview"], mp3, intentos=3, espera=60):
            raise RuntimeError(f"No pude descargar {c['titulo']}")
        inicio = min(9.0, max(0.0, duracion(mp3) - seg - 1))  # el trozo del medio suele ser el estribillo
        ff("-ss", f"{inicio}", "-t", f"{seg}", "-i", str(mp3),
           "-af", f"afade=t=in:d=0.25,afade=t=out:st={seg - 0.35}:d=0.35,apad", "-t", f"{seg}",
           "-ar", "44100", "-ac", "2", str(wav))
        trozos.append(vid)
        audios.append(wav)
        a, b = i * seg, (i + 1) * seg
        eventos.append(f"Dialogue: 1,{ass_tiempo(a)},{ass_tiempo(b)},Numero,,0,0,0,,"
                       r"{\pos(540,820)\fad(150,0)}" + f"#{i + 1}\n")
        eventos.append(f"Dialogue: 1,{ass_tiempo(a + 0.15)},{ass_tiempo(b)},Cancion,,0,0,0,,"
                       r"{\pos(540,1000)\fad(200,0)}" + ass_texto(c["titulo"]).upper() + "\n")
        eventos.append(f"Dialogue: 1,{ass_tiempo(a + 0.3)},{ass_tiempo(b)},Artista,,0,0,0,,"
                       r"{\pos(540,1090)\fad(200,0)}" + ass_texto(c["artista"]) + "\n")
    eventos.insert(0, f"Dialogue: 2,{ass_tiempo(0)},{ass_tiempo(total)},Cabecera,,0,0,0,,{cabecera}\n")
    eventos.append(f"Dialogue: 2,{ass_tiempo(0)},{ass_tiempo(total)},Pie,,0,0,0,,"
                   "¿CUÁL PEGA MÁS FUERTE? COMENTA EL NÚMERO\n")
    subs = carpeta / "subs.ass"
    subs.write_text(CABECERA_ASS + "".join(eventos), encoding="utf-8")
    video, audio = carpeta / "video.mp4", carpeta / "audio.wav"
    unir_videos(trozos, video)
    lista = carpeta / "audio.txt"
    lista.write_text("".join(f"file '{a.resolve()}'\n" for a in audios))
    ff("-f", "concat", "-safe", "0", "-i", str(lista), "-c", "copy", str(audio))
    final = carpeta / "final.mp4"
    ff("-i", str(video), "-i", str(audio), "-vf", f"ass={subs}", "-map", "0:v", "-map", "1:a",
       "-t", f"{total:.2f}", "-c:v", "libx264", "-preset", "medium", "-crf", "20",
       "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(final))
    return {"ruta": final, "titulo": g["titulo"], "descripcion": g.get("descripcion", ""),
            "hashtags": g.get("hashtags", []), "tema": g.get("tema", g["titulo"]),
            "canciones": [c["id"] for c in elegidas],
            "lista": [f"{c['titulo']} - {c['artista']}" for c in elegidas]}


# ----------------------------------------------------------------------
#  PUBLICAR EN BUFFER (cuenta de Buffer del canal 2)
# ----------------------------------------------------------------------
def entrada_buffer(servicio: str, canal_id: str, info: dict, cuando: datetime, cfg: dict) -> dict:
    hashtags = " ".join(info["hashtags"])
    texto_largo = f"{info['titulo']}\n\n{info['descripcion']}\n\n{hashtags}"
    e = {"channelId": canal_id,
         "schedulingType": "notification" if servicio in (cfg.get("con_aviso") or []) else "automatic",
         "mode": "customScheduled", "dueAt": publicar._iso(cuando),
         "assets": [{"video": {"url": info["video_url"], "metadata": {"thumbnailOffset": 1500}}}]}
    if servicio == "youtube":
        e["text"] = f"{info['descripcion']}\n\n{hashtags} #shorts"
        e["metadata"] = {"youtube": {"title": info["titulo"][:100], "categoryId": str(cfg.get("categoria_youtube", "24")),
                                     "privacy": "public", "madeForKids": False}}
    elif servicio == "instagram":
        e["text"] = texto_largo
        e["metadata"] = {"instagram": {"type": "reel", "shouldShareToFeed": True}}
    else:
        e["text"] = texto_largo[:2200]
    return e


def hora_de_hoy(cfg: dict) -> datetime:
    ahora = datetime.now(timezone.utc)
    hh, mm = (int(x) for x in cfg.get("hora_publicacion", "19:00").split(":"))
    hoy = ahora.astimezone(MADRID)
    objetivo = datetime(hoy.year, hoy.month, hoy.day, hh, mm, tzinfo=MADRID).astimezone(timezone.utc)
    return max(objetivo, ahora + timedelta(minutes=40))


def publicar_todo(info: dict, cfg: dict) -> list:
    if not publicar.buffer_configurado():
        return ["⚠️ Aún no está conectado el Buffer del canal 2: el vídeo no se ha programado."]
    cuando = hora_de_hoy(cfg)
    lineas = []
    canales = publicar.canales_buffer()
    if not canales:
        return ["⚠️ El Buffer del canal 2 no tiene redes conectadas todavía."]
    for c in canales:
        if c["service"] not in ("youtube", "instagram", "tiktok"):
            continue
        nombre = publicar.NOMBRES.get(c["service"], c["service"])
        try:
            publicar._crear_post(entrada_buffer(c["service"], c["id"], info, cuando, cfg))
            lineas.append(f"🗓 {nombre}: {cuando.astimezone(MADRID).strftime('%d/%m %H:%M')}")
        except Exception as e:
            lineas.append(f"❌ {nombre}: {str(e)[:200]}")
    return lineas


# ----------------------------------------------------------------------
#  PRINCIPAL
# ----------------------------------------------------------------------
def main() -> int:
    import os
    cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    estado = cargar_estado()
    hoy = datetime.now(MADRID).strftime("%Y-%m-%d")
    forzar = os.environ.get("FORZAR", "") == "1"
    if estado.get("ultimo_dia") == hoy and not forzar:
        log("El vídeo de hoy ya está hecho. Nada que hacer.")
        return 0
    estilos = cfg.get("estilos", ["motivacion", "canciones"])
    elegido = os.environ.get("ESTILO", "").strip()
    if elegido not in estilos:
        ultimo = estado["publicados"][-1]["estilo"] if estado["publicados"] else estilos[-1]
        elegido = estilos[(estilos.index(ultimo) + 1) % len(estilos)] if ultimo in estilos else estilos[0]
    log(f"Hoy toca: {elegido}")
    carpeta = TRABAJO / hoy
    carpeta.mkdir(parents=True, exist_ok=True)
    info = None
    for intento in range(2):
        try:
            info = (crear_motivacion if elegido == "motivacion" else crear_canciones)(cfg, estado, carpeta)
            break
        except Exception as e:
            log(f"Fallo creando el vídeo ({e})")
            if intento == 1:
                telegram.mensaje(f"⚠️ <b>{cfg.get('nombre', 'Canal 2')}</b>: hoy no he podido crear el vídeo.\n"
                                 f"<code>{telegram.esc(str(e)[:300])}</code>\nLo intento otra vez en la próxima ejecución.")
                return 1
    log(f"Vídeo creado: {duracion(info['ruta']):.1f} s")
    info["video_url"] = publicar.alojar_video(info["ruta"], f"canal2-{hoy}-{random.randint(100, 999)}")
    prueba = os.environ.get("PRUEBA", "") == "1"
    lineas = (["🧪 Vídeo de PRUEBA: no se ha programado en ninguna red."] if prueba
              else publicar_todo(info, cfg))
    for l in lineas:
        log(l)
    if not prueba:
        estado["ultimo_dia"] = hoy
    estado["temas"].append(info["tema"])
    estado["canciones"] += info.get("canciones", [])
    estado["publicados"].append({"fecha": hoy, "estilo": elegido, "titulo": info["titulo"], "prueba": prueba,
                                 "programado": any(l.startswith("🗓") for l in lineas)})
    guardar_estado(estado)
    extra = ("\n🎵 " + "\n🎵 ".join(info["lista"])) if info.get("lista") else ""
    pie = (f"📢 <b>{telegram.esc(cfg.get('nombre', 'Canal 2'))}</b> · vídeo de hoy\n"
           f"<b>{telegram.esc(info['titulo'])}</b>{telegram.esc(extra)}\n\n" + "\n".join(telegram.esc(l) for l in lineas))
    try:
        telegram.video(info["ruta"], pie)
    except Exception as e:
        log(f"No pude mandar el vídeo a Telegram ({e})")
        telegram.mensaje(pie)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

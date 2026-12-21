"""Saca la melodía (la voz) de un trozo de canción y la convierte en notas de piano.

1) demucs separa la voz del resto de la canción.
2) pyin (librosa) sigue el tono de la voz y lo convierte en notas (do, re, mi...).
3) Las notas se tocan con un piano (fluidsynth + sonido General MIDI), sin letra.
Cada nota es un "toque" de la bola: así solo suena una nota justo cuando la bola golpea.
"""
import subprocess
from pathlib import Path

import numpy as np

from fabrica.util import log

SONIDOS = ["/usr/share/sounds/sf2/FluidR3_GM.sf2", "/usr/share/sounds/sf2/default-GM.sf2"]


def separar_voz(mp3: Path, carpeta: Path) -> Path:
    carpeta.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["python", "-m", "demucs", "--two-stems", "vocals", "-n", "htdemucs", "-d", "cpu",
                        "-o", str(carpeta), str(mp3)], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"demucs falló: {r.stderr[-400:]}")
    voz = next(carpeta.rglob("vocals.wav"), None)
    resto = next(carpeta.rglob("no_vocals.wav"), None)
    if not voz or not resto:
        raise RuntimeError("demucs no generó la voz")
    destino, destino2 = carpeta / f"{mp3.stem}_voz.wav", carpeta / f"{mp3.stem}_resto.wav"
    voz.rename(destino)
    resto.rename(destino2)
    return destino, destino2


# perfiles de Krumhansl para saber en qué tonalidad está la canción
_MAYOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_MENOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def croma(wav: Path):
    import librosa
    y, sr = librosa.load(str(wav), sr=22050, mono=True)
    c = librosa.feature.chroma_cqt(y=y, sr=sr, hop_length=512)
    return c, sr / 512.0


def tonalidad(c) -> tuple:
    """(tónica 0-11, 'mayor'/'menor') a partir del croma del acompañamiento."""
    media = c.mean(axis=1)
    mejor = (-9, 0, "mayor")
    for t in range(12):
        for modo, perfil in (("mayor", _MAYOR), ("menor", _MENOR)):
            r = np.corrcoef(media, np.roll(perfil, t))[0, 1]
            if r > mejor[0]:
                mejor = (r, t, modo)
    return mejor[1], mejor[2]


def escala(tonica: int, modo: str) -> list:
    pasos = [0, 2, 4, 5, 7, 9, 11] if modo == "mayor" else [0, 2, 3, 5, 7, 8, 10]
    return [(tonica + p) % 12 for p in pasos]


def a_escala(notas: list, pcs: list) -> list:
    """Corrige las notas desafinadas llevándolas a la nota de la escala más cercana."""
    fuera = []
    for a, d, m in notas:
        if m % 12 in pcs:
            fuera.append((a, d, m))
            continue
        arriba, abajo = m + 1, m - 1
        fuera.append((a, d, arriba if arriba % 12 in pcs else abajo))
    return fuera


def acordes(golpes_rel: list, c, cps: float, ini: float, pcs: list, tonica: int) -> list:
    """Un acorde suave (fundamental + tercera + quinta) en cada toque, sacado del acompañamiento."""
    triadas = []
    for k, raiz in enumerate(pcs):
        tercera, quinta = pcs[(k + 2) % 7], pcs[(k + 4) % 7]
        triadas.append((raiz, tercera, quinta))
    notas = []
    for g in golpes_rel:
        f0, f1 = int((ini + g) * cps), int((ini + g + 0.45) * cps) + 1
        trozo = c[:, max(0, f0):max(f0 + 1, f1)].mean(axis=1)
        raiz, ter, qui = max(triadas, key=lambda tr: trozo[tr[0]] * 1.2 + trozo[tr[1]] + trozo[tr[2]])
        base = 48 + raiz
        notas += [(g, 0.35, base, 52), (g, 0.35, 60 + ter if 60 + ter < 72 else 48 + ter, 44),
                  (g, 0.35, 60 + qui if 60 + qui < 72 else 48 + qui, 44)]
    return notas


def notas_de_voz(wav: Path) -> list:
    """Devuelve [(inicio_s, duracion_s, nota_midi)] de la melodía cantada."""
    import librosa
    from scipy.signal import medfilt

    y, sr = librosa.load(str(wav), sr=22050, mono=True)
    hop = 256
    f0, sonoro, prob = librosa.pyin(y, fmin=librosa.note_to_hz("C3"), fmax=librosa.note_to_hz("C6"),
                                    sr=sr, frame_length=2048, hop_length=hop)
    t = librosa.times_like(f0, sr=sr, hop_length=hop)
    midi = librosa.hz_to_midi(np.where(np.isnan(f0), 0, f0) + 1e-9)
    midi = np.where(sonoro & (prob > 0.35), midi, np.nan)
    relleno = np.where(np.isnan(midi), 0, midi)
    suave = medfilt(relleno, 7)
    suave = np.where(np.isnan(midi), np.nan, suave)
    golpes_voz = set(librosa.onset.onset_detect(y=y, sr=sr, hop_length=hop, backtrack=False, units="frames"))
    notas, actual, ini = [], None, 0
    for i, m in enumerate(suave):
        r = None if np.isnan(m) else int(round(m))
        cambio = r != actual or (r is not None and i in golpes_voz and i - ini > 4)
        if cambio:
            if actual is not None and t[i] - t[ini] >= 0.09:
                notas.append((float(t[ini]), float(t[i] - t[ini]), actual))
            actual, ini = r, i
    if actual is not None and t[-1] - t[ini] >= 0.09:
        notas.append((float(t[ini]), float(t[-1] - t[ini]), actual))
    # quitar saltos raros de una sola nota muy corta (errores del seguimiento)
    limpias = []
    for k, n in enumerate(notas):
        if 0 < k < len(notas) - 1 and n[1] < 0.12 and abs(n[2] - notas[k - 1][2]) > 7 and abs(n[2] - notas[k + 1][2]) > 7:
            continue
        limpias.append(n)
    return limpias


def mejor_ventana(notas: list, segundos: float, duracion_total: float) -> float:
    """Busca el trozo de 'segundos' con más notas (suele ser el estribillo)."""
    mejor, inicio_mejor = -1, 0.0
    for ini in np.arange(0, max(0.01, duracion_total - segundos), 0.25):
        dentro = [n for n in notas if ini + 0.1 <= n[0] < ini + segundos - 0.3]
        puntos = len(dentro) + 0.5 * len({n[2] for n in dentro})
        if puntos > mejor:
            mejor, inicio_mejor = puntos, float(ini)
    return inicio_mejor


def ajustar_octava(notas: list, centro: int = 72) -> list:
    """Sube o baja octavas para que la melodía suene clara y brillante (alrededor del do5)."""
    if not notas:
        return notas
    mediana = float(np.median([n[2] for n in notas]))
    salto = int(round((centro - mediana) / 12.0)) * 12
    return [(a, d, min(96, max(55, m + salto))) for a, d, m in notas]


def sintetizar(notas: list, duracion: float, salida: Path, instrumento: int = 0) -> None:
    """Toca las notas con un piano y guarda un wav. Solo suenan las notas, nada más."""
    import mido

    sonido = next((s for s in SONIDOS if Path(s).exists()), None)
    if not sonido:
        raise RuntimeError("Falta el sonido de piano (fluid-soundfont-gm)")
    mid = mido.MidiFile(ticks_per_beat=480)
    pista = mido.MidiTrack()
    mid.tracks.append(pista)
    pista.append(mido.MetaMessage("set_tempo", tempo=500000))  # 120 bpm: 1 s = 960 ticks
    pista.append(mido.Message("program_change", program=instrumento, time=0))
    eventos = []
    for n in notas:
        a, d, m = n[0], n[1], n[2]
        vel = n[3] if len(n) > 3 else 100
        eventos.append((a, 1, m, vel))
        eventos.append((a + max(0.12, min(d, 0.9)), 0, m, 0))
    eventos.sort(key=lambda e: (e[0], e[1]))
    ahora = 0
    for (seg, encendido, m, vel) in eventos:
        tick = int(round(seg * 960))
        delta = max(0, tick - ahora)
        ahora += delta
        if encendido:
            pista.append(mido.Message("note_on", note=int(m), velocity=int(vel), time=delta))
        else:
            pista.append(mido.Message("note_off", note=int(m), velocity=0, time=delta))
    midi_ruta = salida.with_suffix(".mid")
    mid.save(str(midi_ruta))
    crudo = salida.with_name(salida.stem + "_crudo.wav")
    r = subprocess.run(["fluidsynth", "-ni", "-g", "0.9", "-r", "44100", "-F", str(crudo), sonido, str(midi_ruta)],
                       capture_output=True, text=True)
    if r.returncode != 0 or not crudo.exists():
        raise RuntimeError(f"fluidsynth falló: {r.stderr[-300:]}")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(crudo),
                    "-af", f"apad,atrim=0:{duracion:.3f},loudnorm=I=-14:TP=-1.5:LRA=11",
                    "-ar", "44100", "-ac", "2", "-sample_fmt", "s16", str(salida)], check=True)
    log(f"  Melodía tocada: {len(notas)} notas.")

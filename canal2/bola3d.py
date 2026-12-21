"""Escena 3D (Blender, motor Cycles) del estilo "canciones que pegan diferente":
una bola negra con un símbolo dorado recorre un suelo de color, visto desde arriba con sol bajo
(sombras larguísimas), y golpea objetos justo en cada golpe de la canción.

Uso:  python -m canal2.bola3d plan.json carpeta_salida primer_frame ultimo_frame
El plan lo genera canal2/canciones3d.py. Cada ejecución renderiza un trozo de fotogramas, para
poder repartir el trabajo entre varias máquinas de GitHub a la vez.
"""
import json
import math
import random
import sys
from pathlib import Path

import bpy

FPS = 24
RADIO = 0.5
RES_X, RES_Y = 720, 1280   # luego se amplía a 1080x1920 al montar el vídeo


# ----------------------------------------------------------------------
#  MATERIALES
# ----------------------------------------------------------------------
def material(nombre, color, rugosidad=0.5, metal=0.0, emision=None, fuerza=0.0):
    m = bpy.data.materials.new(nombre)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rugosidad
    b.inputs["Metallic"].default_value = metal
    if emision:
        b.inputs["Emission Color"].default_value = (*emision, 1)
        b.inputs["Emission Strength"].default_value = fuerza
    return m


def color_lineal(c):
    """Los colores de la paleta están en sRGB; Blender trabaja en lineal."""
    return tuple(((x + 0.055) / 1.055) ** 2.4 if x > 0.04045 else x / 12.92 for x in c)


# ----------------------------------------------------------------------
#  OBJETOS
# ----------------------------------------------------------------------
def nuevo(op, **kw):
    op(**kw)
    return bpy.context.object


def obstaculo(tipo, x, y, angulo, mats, rnd):
    """Devuelve el objeto 'raíz' (el que se anima al golpearlo)."""
    raiz = bpy.data.objects.new(f"obs_{tipo}", None)
    bpy.context.scene.collection.objects.link(raiz)
    raiz.location = (x, y, 0)
    raiz.rotation_euler = (0, 0, angulo)
    partes = []
    if tipo == "aro":       # aro negro sobre un palo fino
        h = rnd.uniform(1.0, 1.6)
        partes.append(nuevo(bpy.ops.mesh.primitive_cylinder_add, radius=0.035, depth=h, location=(0, 0, h / 2),
                            vertices=12))
        partes.append(nuevo(bpy.ops.mesh.primitive_torus_add, major_radius=0.26, minor_radius=0.055,
                            location=(0, 0, h + 0.2), rotation=(math.radians(90), 0, 0),
                            major_segments=32, minor_segments=10))
        mat = mats["negro"]
    elif tipo == "punta":   # cono negro alto (sombra muy larga)
        partes.append(nuevo(bpy.ops.mesh.primitive_cone_add, radius1=0.2, depth=rnd.uniform(0.8, 1.3),
                            location=(0, 0, 0.5), vertices=24))
        mat = mats["negro"]
    elif tipo == "diamante":
        o = nuevo(bpy.ops.mesh.primitive_cone_add, radius1=0.34, radius2=0.22, depth=0.18, vertices=8,
                  location=(0, 0, 0.75))
        o2 = nuevo(bpy.ops.mesh.primitive_cone_add, radius1=0.34, depth=0.42, vertices=8,
                   location=(0, 0, 0.45), rotation=(math.pi, 0, 0))
        partes += [o, o2]
        mat = mats["blanco"] if rnd.random() < 0.5 else mats["negro_brillo"]
    elif tipo == "barra":   # barra tumbada con remate (como las de la referencia)
        partes.append(nuevo(bpy.ops.mesh.primitive_cylinder_add, radius=0.07, depth=1.1, vertices=16,
                            location=(0, 0, 0.35), rotation=(0, math.radians(90), 0)))
        partes.append(nuevo(bpy.ops.mesh.primitive_cylinder_add, radius=0.14, depth=0.2, vertices=24,
                            location=(0.6, 0, 0.35), rotation=(0, math.radians(90), 0)))
        mat = mats["negro"]
    else:                   # "gota": forma alargada tumbada
        o = nuevo(bpy.ops.mesh.primitive_uv_sphere_add, radius=0.3, location=(0, 0, 0.18), segments=24,
                  ring_count=12)
        o.scale = (1.9, 0.55, 0.45)
        partes.append(o)
        mat = mats["negro_brillo"]
    for p in partes:
        p.data.materials.append(mat)
        p.parent = raiz
        if tipo in ("gota", "aro"):
            bpy.context.view_layer.objects.active = p
            bpy.ops.object.shade_smooth()
    return raiz


def bola(mats):
    b = nuevo(bpy.ops.mesh.primitive_uv_sphere_add, radius=RADIO, location=(0, 0, RADIO), segments=64,
              ring_count=32)
    bpy.ops.object.shade_smooth()
    b.data.materials.append(mats["bola"])
    # símbolo dorado brillante encima (aro + "S"), que gira
    simbolo = bpy.data.objects.new("simbolo", None)
    bpy.context.scene.collection.objects.link(simbolo)
    simbolo.parent = b
    simbolo.location = (0, 0, RADIO * 0.93)
    aro = nuevo(bpy.ops.mesh.primitive_torus_add, major_radius=0.27, minor_radius=0.03, location=(0, 0, 0),
                major_segments=48, minor_segments=8)
    aro.data.materials.append(mats["oro"])
    aro.parent = simbolo
    bpy.ops.object.text_add(location=(0, 0, 0))
    s = bpy.context.object
    s.data.body = "S"
    s.data.align_x = "CENTER"
    s.data.align_y = "CENTER"
    s.data.size = 0.42
    s.data.extrude = 0.02
    s.data.materials.append(mats["oro"])
    s.parent = simbolo
    return b, simbolo


# ----------------------------------------------------------------------
#  ESCENA
# ----------------------------------------------------------------------
def construir(plan: dict):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    rnd = random.Random(plan["semilla"])
    mats = {
        "bola": material("bola", (0.008, 0.008, 0.01), 0.12, 0.2),
        "negro": material("negro", (0.012, 0.012, 0.014), 0.35),
        "negro_brillo": material("negro_brillo", (0.01, 0.01, 0.012), 0.12, 0.1),
        "blanco": material("blanco", (0.85, 0.88, 0.92), 0.25),
        "oro": material("oro", (1.0, 0.72, 0.25), 0.3, 0.6, (1.0, 0.62, 0.18), 9.0),
    }
    # suelo con color que cambia en cada canción
    suelo_mat = material("suelo", (0.2, 0.2, 0.2), 0.9)
    bpy.ops.mesh.primitive_plane_add(size=600, location=(0, 0, 0))
    bpy.context.object.data.materials.append(suelo_mat)
    mundo = bpy.data.worlds.new("mundo")
    sc.world = mundo
    mundo.use_nodes = True
    fondo = mundo.node_tree.nodes["Background"]
    fondo.inputs[1].default_value = 0.85
    base = suelo_mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"]
    for i, seg in enumerate(plan["segmentos"]):
        c = color_lineal(seg["color"])
        cielo = color_lineal(tuple(min(1, x * 1.35 + 0.08) for x in seg["color"]))
        f0 = int(seg["inicio"] * FPS) + (4 if i else 1)
        f1 = max(f0 + 1, int(seg["fin"] * FPS) - 4)
        for fr in (f0, f1):  # color fijo durante la canción y fundido corto al cambiar
            base.default_value = (*c, 1)
            base.keyframe_insert("default_value", frame=fr)
            fondo.inputs[0].default_value = (*cielo, 1)
            fondo.inputs[0].keyframe_insert("default_value", frame=fr)
    # sol bajo: sombras muy largas
    bpy.ops.object.light_add(type="SUN", rotation=(math.radians(79), 0, math.radians(plan.get("sol", -35))))
    sol = bpy.context.object.data
    sol.energy = 5.2
    sol.angle = math.radians(1.2)

    # recorrido: un obstáculo en cada golpe
    golpes = plan["golpes"]
    tipos = ["aro", "aro", "punta", "diamante", "barra", "gota"]
    x = y = 0.0
    puntos = []
    lado = rnd.choice([-1, 1])
    t_prev = 0.0
    for k, t in enumerate(golpes):
        hueco = t - t_prev
        t_prev = t
        paso = max(0.95, min(2.8, hueco * 4.2)) * rnd.uniform(0.85, 1.15)  # notas rápidas: saltos cortos
        if rnd.random() < 0.75:  # zigzag: casi siempre cambia de lado
            lado = -lado
        direccion = lado * rnd.uniform(0.45, 1.15)
        if abs(x) > 3.5 and (x > 0) == (direccion > 0):
            direccion = -direccion
        x += math.sin(direccion) * paso
        y += math.cos(direccion) * paso
        puntos.append((t, x, y))
    obst = []
    for k, (t, px, py) in enumerate(puntos):
        o = obstaculo(rnd.choice(tipos), px, py, rnd.uniform(-1, 1), mats, rnd)
        obst.append((t, o))
    # adornos que no se golpean
    for (t, px, py) in [(0, 0, -6), (0, 0, -3)] + puntos:
        for _ in range(3):
            ax, ay = px + rnd.uniform(-6.5, 6.5), py + rnd.uniform(-4.0, 4.0)
            if all((ax - qx) ** 2 + (ay - qy) ** 2 > 1.6 for _, qx, qy in puntos):
                obstaculo(rnd.choice(tipos), ax, ay, rnd.uniform(-1.5, 1.5), mats, rnd)

    # animación de la bola: llega a cada obstáculo justo en su golpe (se queda pegada a su lado)
    b, simbolo = bola(mats)
    total_frames = int(math.ceil(plan["duracion"] * FPS))
    llegada = []
    previo = (0.0, 0.0)
    for (t, px, py) in puntos:
        dx, dy = px - previo[0], py - previo[1]
        d = math.hypot(dx, dy) or 1
        llegada.append((t, px - dx / d * (RADIO + 0.25), py - dy / d * (RADIO + 0.25)))
        previo = (px, py)
    trayecto = [(0.0, 0.0, -2.0)] + llegada

    def posicion(t):
        for i in range(len(trayecto) - 1):
            t0, x0, y0 = trayecto[i]
            t1, x1, y1 = trayecto[i + 1]
            if t0 <= t <= t1:
                u = (t - t0) / max(1e-3, t1 - t0)
                e = u * u * (3 - 2 * u)
                h = min(1.3, 0.15 + (t1 - t0) * 1.1)
                return x0 + (x1 - x0) * e, y0 + (y1 - y0) * e, RADIO + h * math.sin(math.pi * u)
        t1, x1, y1 = trayecto[-1]
        return x1, y1, RADIO

    camara_obj = None
    bpy.ops.object.camera_add(rotation=(math.radians(plan.get("inclinacion", 18)), 0, 0))
    camara_obj = bpy.context.object
    camara_obj.data.lens = 33
    sc.camera = camara_obj
    cx, cy = 0.0, -1.0
    giro = 0.0
    for f in range(1, total_frames + 2):
        t = (f - 1) / FPS
        bx, by, bz = posicion(t)
        b.location = (bx, by, bz)
        b.keyframe_insert("location", frame=f)
        # el símbolo gira despacio y da un giro rápido en cada golpe
        cerca = min((abs(t - g) for g in golpes), default=9)
        giro += 0.03 + (0.25 if cerca < 0.12 else 0)
        simbolo.rotation_euler = (0, 0, giro)
        simbolo.keyframe_insert("rotation_euler", frame=f)
        cx += (bx - cx) * 0.10
        cy += (by + 0.8 - cy) * 0.10
        camara_obj.location = (cx, cy - 4.6, 13.5)
        camara_obj.keyframe_insert("location", frame=f)
    # reacción de cada obstáculo al golpe: rebote de tamaño y meneo
    for (t, o) in obst:
        f = int(round(t * FPS)) + 1
        for df, esc, rot in ((-1, 1.0, 0.0), (1, 1.28, 0.25), (4, 0.92, -0.12), (8, 1.0, 0.0)):
            o.scale = (esc, esc, esc)
            o.keyframe_insert("scale", frame=f + df)
            o.rotation_euler = (rot * 0.6, rot, o.rotation_euler[2])
            o.keyframe_insert("rotation_euler", frame=f + df)

    # ajustes de render (Cycles en CPU, rápido)
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = 8
    sc.cycles.use_adaptive_sampling = True
    sc.cycles.adaptive_threshold = 0.05
    sc.cycles.max_bounces = 2
    sc.cycles.diffuse_bounces = 1
    sc.cycles.glossy_bounces = 1
    sc.cycles.transmission_bounces = 0
    sc.cycles.transparent_max_bounces = 2
    sc.cycles.use_denoising = True
    sc.cycles.denoiser = "OPENIMAGEDENOISE"
    sc.render.use_persistent_data = True
    sc.render.resolution_x, sc.render.resolution_y = RES_X, RES_Y
    sc.render.resolution_percentage = 100
    sc.render.fps = FPS
    sc.render.image_settings.file_format = "JPEG"
    sc.render.image_settings.quality = 94
    sc.view_settings.view_transform = "AgX"
    sc.view_settings.look = "AgX - Medium High Contrast"
    return sc


def main():
    plan = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    salida = Path(sys.argv[2])
    salida.mkdir(parents=True, exist_ok=True)
    primero, ultimo = int(sys.argv[3]), int(sys.argv[4])
    sc = construir(plan)
    sc.frame_start, sc.frame_end = primero, ultimo
    sc.render.filepath = str(salida / "f_")
    bpy.ops.render.render(animation=True)


if __name__ == "__main__":
    main()

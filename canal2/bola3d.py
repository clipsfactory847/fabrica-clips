"""Escena 3D (Blender, Cycles) igual que los vídeos de "Songs That Hit Different":
una PARED de color vista de frente, con "teclas" negras (paletas con forma de gota clavadas a la
pared con un soporte). Una bola negra con un símbolo dorado cae por la pared rebotando de tecla
en tecla; cada rebote es exactamente una nota de la canción. Al golpearla, la tecla se ilumina
(raya blanca y estrella). El sol entra rasante desde la derecha: sombras larguísimas hacia la izquierda.

Uso:  python -m canal2.bola3d plan.json carpeta_salida primer_frame ultimo_frame
"""
import json
import math
import random
import sys
from pathlib import Path

import bpy
from mathutils import Vector

FPS = 24
R = 0.42            # radio de la bola
DELANTE = 0.85      # distancia de la bola y las teclas a la pared
G = 16.0            # gravedad (unidades/s²)
RES_X, RES_Y = 720, 1280


def material(nombre, color, rug=0.5, metal=0.0, emision=None, fuerza=0.0):
    m = bpy.data.materials.new(nombre)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rug
    b.inputs["Metallic"].default_value = metal
    if emision:
        b.inputs["Emission Color"].default_value = (*emision, 1)
        b.inputs["Emission Strength"].default_value = fuerza
    return m


def lineal(c):
    return tuple(((x + 0.055) / 1.055) ** 2.4 if x > 0.04045 else x / 12.92 for x in c)


def nuevo(op, **kw):
    op(**kw)
    return bpy.context.object


# ----------------------------------------------------------------------
#  FÍSICA: de nota en nota
# ----------------------------------------------------------------------
def trayectoria(golpes: list, semilla: int):
    """Puntos de contacto (en el plano de la pared: x horizontal, z vertical) y velocidades."""
    rnd = random.Random(semilla)
    t_ini = max(0.35, golpes[0] - 0.55)
    contactos = [(golpes[0], 0.0, 0.0)]
    direccion = rnd.choice([-1, 1])
    for i in range(len(golpes) - 1):
        dt = golpes[i + 1] - golpes[i]
        if rnd.random() < 0.3 or abs(contactos[-1][1]) > 2.2 and (contactos[-1][1] > 0) == (direccion > 0):
            direccion = -direccion
        dx = direccion * max(0.75, min(2.4, 3.8 * dt)) * rnd.uniform(0.85, 1.15)
        dz = -(0.32 * G * dt * dt) - 0.25
        _, x, z = contactos[-1]
        contactos.append((golpes[i + 1], x + dx, z + dz))
    salida = []
    for i in range(len(contactos) - 1):
        t0, x0, z0 = contactos[i]
        t1, x1, z1 = contactos[i + 1]
        dt = max(1e-3, t1 - t0)
        salida.append(((x1 - x0) / dt, (z1 - z0 + 0.5 * G * dt * dt) / dt))
    salida.append((salida[-1][0] if salida else 1.0, 2.0))  # tras la última nota sigue cayendo
    llegada = []
    for i in range(len(contactos)):
        if i == 0:
            llegada.append((0.0, -G * (contactos[0][0] - t_ini)))
        else:
            t0 = contactos[i - 1][0]
            dt = contactos[i][0] - t0
            vx, vz = salida[i - 1]
            llegada.append((vx, vz - G * dt))
    z_ini = 0.5 * G * (contactos[0][0] - t_ini) ** 2
    return contactos, salida, llegada, (t_ini, 0.0, z_ini)


def posicion(t, contactos, salida, inicio):
    t_ini, x_ini, z_ini = inicio
    if t <= t_ini:
        return x_ini, z_ini
    if t <= contactos[0][0]:
        tau = t - t_ini
        return x_ini, z_ini - 0.5 * G * tau * tau
    for i in range(len(contactos)):
        t0, x0, z0 = contactos[i]
        t1 = contactos[i + 1][0] if i + 1 < len(contactos) else 1e9
        if t0 <= t <= t1:
            tau = t - t0
            vx, vz = salida[i]
            return x0 + vx * tau, z0 + vz * tau - 0.5 * G * tau * tau
    return contactos[-1][1], contactos[-1][2]


# ----------------------------------------------------------------------
#  OBJETOS
# ----------------------------------------------------------------------
def estrella_mesh(nombre, radio=0.07):
    import bmesh
    m = bpy.data.meshes.new(nombre)
    bm = bmesh.new()
    pts = []
    for k in range(10):
        a = math.pi / 2 + k * math.pi / 5
        r = radio if k % 2 == 0 else radio * 0.45
        pts.append(bm.verts.new((r * math.cos(a), 0, r * math.sin(a))))
    bm.faces.new(pts)
    bm.to_mesh(m)
    bm.free()
    return m


def tecla(i, cx, cz, angulo, mats, luz_mat, estrella):
    """Paleta negra en forma de gota (cara hacia la cámara) + soporte a la pared + raya y estrella."""
    raiz = bpy.data.objects.new(f"tecla{i}", None)
    bpy.context.scene.collection.objects.link(raiz)
    raiz.location = (cx, -DELANTE, cz)
    raiz.rotation_euler = (0, -angulo, 0)
    gota = nuevo(bpy.ops.mesh.primitive_uv_sphere_add, radius=0.5, segments=32, ring_count=16)
    gota.scale = (1.15, 0.13, 0.27)
    bpy.ops.object.shade_smooth()
    for v in gota.data.vertices:  # una punta más fina: forma de gota
        if v.co.x < 0:
            f = 1 + v.co.x * 1.5
            v.co.z *= max(0.15, f)
    gota.data.materials.append(mats["tecla"])
    gota.parent = raiz
    vara = nuevo(bpy.ops.mesh.primitive_cylinder_add, radius=0.035, depth=DELANTE, vertices=12,
                 location=(0.25, DELANTE / 2, 0), rotation=(math.radians(90), 0, 0))
    vara.data.materials.append(mats["metal"])
    vara.parent = raiz
    tope = nuevo(bpy.ops.mesh.primitive_cone_add, radius1=0.11, radius2=0.04, depth=0.12, vertices=16,
                 location=(0.25, DELANTE - 0.06, 0), rotation=(math.radians(-90), 0, 0))
    tope.data.materials.append(mats["metal"])
    tope.parent = raiz
    raya = nuevo(bpy.ops.mesh.primitive_cube_add, size=1, location=(-0.05, -0.075, 0.07))
    raya.scale = (0.62, 0.01, 0.022)
    raya.data.materials.append(luz_mat)
    raya.parent = raiz
    est = bpy.data.objects.new(f"estrella{i}", estrella.copy())
    bpy.context.scene.collection.objects.link(est)
    est.location = (0.32, -0.08, 0.02)
    est.data.materials.append(luz_mat)
    est.parent = raiz
    return raiz


def bola(mats):
    b = nuevo(bpy.ops.mesh.primitive_uv_sphere_add, radius=R, segments=64, ring_count=32)
    bpy.ops.object.shade_smooth()
    b.data.materials.append(mats["bola"])
    simbolo = bpy.data.objects.new("simbolo", None)
    bpy.context.scene.collection.objects.link(simbolo)
    simbolo.parent = b
    simbolo.location = (0, -R * 0.96, 0)
    simbolo.rotation_euler = (math.radians(90), 0, 0)
    aro = nuevo(bpy.ops.mesh.primitive_torus_add, major_radius=R * 0.58, minor_radius=0.028,
                major_segments=48, minor_segments=8)
    aro.data.materials.append(mats["oro"])
    aro.parent = simbolo
    bpy.ops.object.text_add()
    s = bpy.context.object
    s.data.body = "S"
    s.data.align_x = "CENTER"
    s.data.align_y = "CENTER"
    s.data.size = R * 0.95
    s.data.extrude = 0.015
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
        "bola": material("bola", (0.006, 0.006, 0.008), 0.1, 0.25),
        "tecla": material("tecla", (0.008, 0.008, 0.01), 0.22, 0.1),
        "metal": material("metal", (0.55, 0.5, 0.4), 0.3, 1.0),
        "oro": material("oro", (1.0, 0.72, 0.25), 0.3, 0.6, (1.0, 0.62, 0.18), 7.0),
    }
    pared_mat = material("pared", (0.2, 0.2, 0.2), 0.85)
    bpy.ops.mesh.primitive_plane_add(size=400, location=(0, 0, 0), rotation=(math.radians(90), 0, 0))
    bpy.context.object.data.materials.append(pared_mat)
    mundo = bpy.data.worlds.new("mundo")
    sc.world = mundo
    mundo.use_nodes = True
    fondo = mundo.node_tree.nodes["Background"]
    fondo.inputs[1].default_value = 0.7
    base = pared_mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"]
    for i, seg in enumerate(plan["segmentos"]):
        c = lineal(seg["color"])
        cielo = lineal(tuple(min(1, x * 1.3 + 0.1) for x in seg["color"]))
        f0 = int(seg["inicio"] * FPS) + (4 if i else 1)
        f1 = max(f0 + 1, int(seg["fin"] * FPS) - 4)
        for fr in (f0, f1):
            base.default_value = (*c, 1)
            base.keyframe_insert("default_value", frame=fr)
            fondo.inputs[0].default_value = (*cielo, 1)
            fondo.inputs[0].keyframe_insert("default_value", frame=fr)
    bpy.ops.object.light_add(type="SUN")
    sol = bpy.context.object
    direccion = Vector((-1.0, 0.26, -0.12)).normalized()
    sol.rotation_euler = direccion.to_track_quat("-Z", "Y").to_euler()
    sol.data.energy = 5.5
    sol.data.angle = math.radians(1.0)
    sol.data.color = (1.0, 0.97, 0.92)

    golpes = plan["golpes"]
    contactos, salida, llegada, inicio = trayectoria(golpes, plan["semilla"])
    total_frames = int(math.ceil(plan["duracion"] * FPS))
    estrella = estrella_mesh("estrella")
    luces = []
    for i, (t, x, z) in enumerate(contactos):
        vin, vout = Vector((llegada[i][0], 0, llegada[i][1])), Vector((salida[i][0], 0, salida[i][1]))
        n = (vout - vin)
        n = n.normalized() if n.length > 1e-6 else Vector((0, 0, 1))
        angulo = math.atan2(n.z, n.x) - math.pi / 2
        centro = Vector((x, 0, z)) - n * (R + 0.06)
        luz = material(f"luz{i}", (0.03, 0.03, 0.035), 0.4, 0.0, (1, 1, 1), 0.0)
        o = tecla(i, centro.x, centro.z, angulo + rnd.uniform(-0.08, 0.08), mats, luz, estrella)
        luces.append((t, o, luz))

    b, simbolo = bola(mats)
    bpy.ops.object.camera_add(rotation=(math.radians(90 - plan.get("inclinacion", 4)), 0, 0))
    cam = bpy.context.object
    cam.data.lens = 38
    sc.camera = cam
    cx, cz = 0.0, inicio[2]
    giro = 0.0
    for f in range(1, total_frames + 2):
        t = (f - 1) / FPS
        x, z = posicion(t, contactos, salida, inicio)
        b.location = (x, -DELANTE, z)
        b.keyframe_insert("location", frame=f)
        cerca = min((abs(t - g) for g in golpes), default=9)
        giro += 0.04 + (0.3 if cerca < 0.1 else 0)
        simbolo.rotation_euler = (math.radians(90), giro, 0)
        simbolo.keyframe_insert("rotation_euler", frame=f)
        cx += (x * 0.6 - cx) * 0.08
        cz += (z - 0.6 - cz) * 0.14
        cam.location = (cx, -11.0, cz)
        cam.keyframe_insert("location", frame=f)
    for (t, o, luz) in luces:
        f = int(round(t * FPS)) + 1
        em = luz.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"]
        for df, val in ((-1, 0.0), (0, 9.0), (3, 4.0)):
            em.default_value = val
            em.keyframe_insert("default_value", frame=max(1, f + df))
        rot0 = o.rotation_euler[1]
        for df, d in ((-1, 0.0), (1, -0.18), (4, 0.07), (8, 0.0)):
            o.rotation_euler = (0, rot0 + d, 0)
            o.keyframe_insert("rotation_euler", frame=max(1, f + df))

    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = 10
    sc.cycles.use_adaptive_sampling = True
    sc.cycles.adaptive_threshold = 0.05
    sc.cycles.max_bounces = 3
    sc.cycles.diffuse_bounces = 1
    sc.cycles.glossy_bounces = 2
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

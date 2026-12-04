"""Each kind of picture, put together: the room box, its window and light, the floor and walls,
the fittings and the furniture its furnishing level brings ("unfurnished", "semi", "full";
Bengaluru's semi-furnished = wardrobes, kitchen cabinets, fans, lights and curtains).

Pictures are drawn at twice their size and shrunk (smooth edges), then get the DEMO badge.
"""

from __future__ import annotations

import math
import random

from PIL import Image, ImageDraw

from apps.demo.render import furniture as f
from apps.demo.render.canvas import Canvas, bold_font, lighten, mix, shade, stamp_badge
from apps.demo.render.interior import (
    SUN_DIRECTIONS,
    Opening,
    Room,
    Wall,
    WindowStyle,
    ac_unit,
    ceiling_fan,
    ceiling_lights,
    curtains,
    draw_door,
    draw_floor_tiles,
    draw_floor_wood,
    draw_room_edges,
    draw_skirting,
    draw_wall_tiles,
    draw_walls,
    draw_window,
    light_patches,
    mirror_quad,
    outside_view,
    switch_board,
    tube_light,
    vignette,
    wall_art,
    wall_colours,
    window_glow,
)
from apps.demo.render.palette import Palette, palette_for
from apps.demo.render.scene import Camera, Light, Painter, Scene

KINDS = ("building", "living", "bedroom", "kitchen", "bathroom", "balcony")
FURNISHING = ("unfurnished", "semi", "full")
SUPERSAMPLE = 2


def draw(
    kind: str, *, seed: int, furnishing: str = "semi", size: tuple[int, int] = (1600, 1200)
) -> Image.Image:
    """One picture of a demo home's room (or its building), with the DEMO badge."""
    if kind not in KINDS:
        raise ValueError(f"unknown room kind {kind!r}")
    if furnishing not in FURNISHING:
        raise ValueError(f"unknown furnishing {furnishing!r}")
    rng = random.Random(f"{kind}:{seed}:{furnishing}")  # noqa: S311 - drawing, not security
    palette = palette_for(seed)
    big = (size[0] * SUPERSAMPLE, size[1] * SUPERSAMPLE)
    image = BUILDERS[kind](big, rng, palette, furnishing)
    return stamp_badge(image.resize(size, Image.Resampling.LANCZOS))


def _start(
    size,
    room: Room,
    sun: str,
    *,
    cam_x: float,
    cam_z: float = 0.25,
    eye: float = 1.3,
    fov: float = 74,
    yaw: float = 0.0,
    horizon: float = 0.5,
) -> tuple[Painter, Scene]:
    canvas = Canvas(size, (240, 238, 232))
    camera = Camera.for_canvas(
        size, (cam_x, eye, cam_z), fov_degrees=fov, yaw_degrees=yaw, horizon=horizon
    )
    painter = Painter(canvas, camera, Light(direction=SUN_DIRECTIONS[sun]))
    return painter, Scene(painter)


def _finish(p: Painter, room: Room) -> Image.Image:
    draw_room_edges(p, room)
    vignette(p)
    return p.canvas.image


def _view_side(sun: str) -> tuple[float, float]:
    """Stand on the far side from the window and turn a little toward it: (camera x share, yaw)."""
    return (0.62, -7.0) if sun == "left" else (0.38, 7.0)


def _other(wall: str) -> str:
    return "right" if wall == "left" else "left"


def _window_style(pal: Palette, rng: random.Random, *, panes: int = 2) -> WindowStyle:
    return WindowStyle(
        frame=pal.trim,
        grill=(70, 72, 76) if rng.random() < 0.7 else None,
        sill=(202, 196, 188),
        panes=panes,
        transom=rng.random() < 0.4,
    )


def _floor(
    p: Painter,
    room: Room,
    pal: Palette,
    rng: random.Random,
    *,
    wood: bool = False,
    size: float = 0.6,
) -> None:
    if wood:
        draw_floor_wood(
            p, room, pal.wood if pal.floor_kind == "wood" else lighten(pal.wood, 0.25), rng=rng
        )
    else:
        draw_floor_tiles(p, room, pal.floor, rng=rng, size=size)
    draw_skirting(p, room, shade(pal.floor, 0.86))


# --- Rooms ------------------------------------------------------------------------------------


def _living(size, rng: random.Random, pal: Palette, furnishing: str) -> Image.Image:
    room = Room(rng.uniform(3.9, 4.4), rng.uniform(4.6, 5.2), 2.9)
    w, d = room.width, room.depth
    sun = rng.choice(["left", "right"])
    share, yaw = _view_side(sun)
    p, scene = _start(size, room, sun, cam_x=w * share, yaw=yaw, fov=76)
    accent_on = "back" if furnishing != "unfurnished" else None
    colours = wall_colours(pal.wall, pal.accent_wall, accent_on)
    draw_walls(p, room, colours, pal.ceiling, sun)
    _floor(p, room, pal, rng, size=0.8)
    window = Opening(sun, d * 0.34, 1.7, 0.75, 1.45)
    draw_window(p, room, window, colours[sun], _window_style(pal, rng, panes=3), rng=rng)
    window_glow(p, room, window)
    light_patches(p, room, window, 3)
    # The door: on the back wall, in the corner away from the window.
    door_s = w - 1.15 if sun == "left" else 0.25
    draw_door(
        p,
        room,
        Opening("back", door_s, 0.9, 0.0, 2.1),
        pal.wood_dark,
        shade(pal.wood_dark, 0.85),
        handle=(196, 186, 160),
    )
    switch_board(p, room, "back", door_s - 0.35 if sun == "left" else door_s + 1.25)
    ceiling_lights(
        p, room, [(w * 0.3, d * 0.3), (w * 0.7, d * 0.3), (w * 0.3, d * 0.75), (w * 0.7, d * 0.75)]
    )
    sofa_x0 = 0.55 if sun == "left" else w - 2.55
    sofa_x1 = sofa_x0 + 2.0
    tv_wall = _other(sun)
    accents = [pal.accent, pal.accent2, pal.accent3]
    if furnishing == "full":
        wall_art(
            p,
            room,
            "back",
            sofa_x0 + 0.45,
            sofa_x1 - 0.45,
            1.42,
            2.0,
            rng=rng,
            colours=accents,
            frame=pal.wood_dark,
        )
        f.rug(
            p,
            sofa_x0 + 0.05,
            d - 2.5,
            sofa_x1 - 0.05,
            d - 0.85,
            lighten(pal.accent3, 0.45),
            pal.accent3,
        )
        f.sofa(
            scene,
            sofa_x0,
            sofa_x1,
            d - 0.03,
            pal.fabric,
            [pal.accent, pal.accent2, pal.accent3],
            pal.wood_dark,
        )
        f.coffee_table(
            scene,
            (sofa_x0 + sofa_x1) / 2,
            d - 2.15,
            d - 1.45,
            pal.wood,
            pal.wood_dark,
            rng,
            [pal.accent2, pal.accent, pal.accent3],
        )
        plant_x = 0.3 if sun == "left" else w - 0.3
        f.plant(scene, plant_x, d - 1.3, pot=pal.accent, rng=rng, tall=1.2)
    if furnishing in ("semi", "full"):
        f.tv_unit(
            scene,
            room,
            tv_wall,
            d * 0.4,
            d * 0.4 + 1.6,
            pal.wood,
            pal.dark,
            tv=furnishing == "full",
        )
        curtains(scene, room, window, pal.accent3 if furnishing == "full" else pal.fabric)
    ceiling_fan(scene, room, w / 2, d * 0.5, (236, 234, 228), turn=rng.uniform(0, 2))
    scene.draw()
    return _finish(p, room)


def _bedroom(size, rng: random.Random, pal: Palette, furnishing: str) -> Image.Image:
    room = Room(rng.uniform(3.4, 3.8), rng.uniform(3.9, 4.3), 2.85)
    w, d = room.width, room.depth
    sun = rng.choice(["left", "right"])
    share, yaw = _view_side(sun)
    p, scene = _start(size, room, sun, cam_x=w * share, yaw=yaw, fov=78)
    colours = wall_colours(pal.wall, pal.accent_wall if furnishing == "full" else None, "back")
    draw_walls(p, room, colours, pal.ceiling, sun)
    _floor(p, room, pal, rng, wood=pal.floor_kind == "wood")
    window = Opening(sun, d * 0.3, 1.4, 0.8, 1.35)
    draw_window(p, room, window, colours[sun], _window_style(pal, rng), rng=rng)
    window_glow(p, room, window)
    light_patches(p, room, window, 2)
    switch_board(p, room, "back", 0.45 if sun == "right" else w - 0.45, wide=0.2)
    ceiling_lights(p, room, [(w * 0.5, d * 0.25), (w * 0.5, d * 0.78)])
    bed_x = w * 0.5 + (0.15 if sun == "left" else -0.15)
    if furnishing == "full":
        wall_art(
            p,
            room,
            "back",
            bed_x - 0.7,
            bed_x + 0.7,
            1.45,
            1.95,
            rng=rng,
            colours=[pal.accent, pal.accent2, pal.accent3],
            frame=pal.wood_dark,
        )
        f.rug(
            p, bed_x - 1.25, d - 2.6, bed_x + 1.25, d - 1.2, lighten(pal.accent2, 0.5), pal.accent2
        )
        f.bed(
            scene,
            bed_x,
            d - 0.02,
            pal.wood,
            pal.bedding,
            [(250, 248, 244), lighten(pal.accent, 0.4)],
            pal.accent,
        )
        for x in (bed_x - 1.35, bed_x + 0.9):
            f.side_table(scene, x, d - 0.45, pal.wood, lamp=(246, 236, 214))
        ac_unit(scene, room, "back", bed_x, y=2.32)
    if furnishing in ("semi", "full"):
        wardrobe_wall = _other(sun)
        f.wardrobe(scene, room, wardrobe_wall, d * 0.12, d * 0.12 + 1.8, pal.cabinet, pal.steel)
        curtains(scene, room, window, pal.accent2 if furnishing == "full" else pal.fabric)
    if furnishing == "full" and rng.random() < 0.6:
        f.plant(
            scene,
            w - 0.35 if sun == "right" else 0.35,
            d * 0.55,
            pot=pal.accent3,
            rng=rng,
            tall=0.8,
        )
    ceiling_fan(scene, room, w / 2, d * 0.48, (236, 234, 228), turn=rng.uniform(0, 2))
    scene.draw()
    return _finish(p, room)


def _kitchen(size, rng: random.Random, pal: Palette, furnishing: str) -> Image.Image:
    room = Room(rng.uniform(2.9, 3.3), rng.uniform(3.2, 3.7), 2.85)
    w, d = room.width, room.depth
    side = rng.choice(["left", "right"])  # the side counter's wall
    p, scene = _start(
        size,
        room,
        "back",
        cam_x=w * (0.6 if side == "left" else 0.4),
        yaw=-6 if side == "left" else 6,
        fov=80,
        eye=1.38,
    )
    colours = wall_colours(pal.wall, None, None)
    draw_walls(p, room, colours, pal.ceiling, "back")
    _floor(p, room, pal, rng, size=0.45)
    tile = mix(pal.bath_tile, pal.accent3, 0.18)
    draw_wall_tiles(p, room, "back", tile, s0=0, s1=w, y0=0.9, y1=1.52, tile=(0.3, 0.15), rng=rng)
    draw_wall_tiles(
        p, room, side, tile, s0=d - 2.3, s1=d, y0=0.9, y1=1.52, tile=(0.3, 0.15), rng=rng
    )
    window = Opening("back", w / 2 - 0.55, 1.1, 1.08, 0.95)
    draw_window(p, room, window, colours["back"], _window_style(pal, rng), rng=rng)
    window_glow(p, room, window, strength=0.14)
    tube_light(p, room, _other(side), d * 0.55)
    modular = furnishing != "unfurnished"
    counter = {
        "cabinet": pal.cabinet,
        "top": pal.counter,
        "plinth": shade(pal.cabinet, 0.6),
        "handle": pal.steel,
        "doors": modular,
    }
    f.counter_run(scene, room, "back", 0.0, w, **counter)
    f.counter_run(scene, room, side, d - 2.3, d - 0.6, **counter)
    f.sink(scene, room, "back", w / 2, pal.steel)
    hob_s = d - 1.45
    if modular:
        for s0, s1 in ((0.0, window.start - 0.1), (window.end + 0.1, w)):
            if s1 - s0 > 0.45:
                f.wall_cabinets(scene, room, "back", s0, s1, pal.cabinet, pal.steel)
        f.chimney(scene, room, side, hob_s, pal.steel)
    f.hob(scene, room, side, hob_s, pal.dark)
    if furnishing == "full":
        fridge_x = w - 0.78 if side == "left" else 0.08
        f.fridge(scene, fridge_x, d - 1.34, pal.steel, (90, 92, 96))
        f.plant(scene, w / 2 + 0.75, d - 0.3, pot=pal.accent, rng=rng, tall=0.3)
    scene.draw()
    return _finish(p, room)


def _bathroom(size, rng: random.Random, pal: Palette, furnishing: str) -> Image.Image:
    room = Room(rng.uniform(2.0, 2.3), rng.uniform(2.4, 2.8), 2.75)
    w, d = room.width, room.depth
    p, scene = _start(size, room, "back", cam_x=w * 0.45, cam_z=-0.45, yaw=3, fov=84, eye=1.5)
    colours = wall_colours(lighten(pal.wall, 0.2), None, None)
    draw_walls(p, room, colours, pal.ceiling, "back")
    draw_floor_tiles(p, room, shade(pal.bath_tile, 0.9), rng=rng, size=0.3)
    band = (1.2, pal.bath_accent)
    for wall in ("back", "left", "right"):
        length = w if wall == "back" else d
        draw_wall_tiles(
            p,
            room,
            wall,
            pal.bath_tile,
            s0=0,
            s1=length,
            y0=0,
            y1=2.1,
            tile=(0.3, 0.6),
            rng=rng,
            band=band,
        )
    vent = Opening("back", 0.25, 0.6, 2.12, 0.42)
    draw_window(
        p, room, vent, colours["back"], WindowStyle(frame=pal.trim, grill=None, panes=1), rng=rng
    )
    face = Wall(room, "left")
    mirror_quad(p, face.rect(d * 0.45 - 0.35, d * 0.45 + 0.35, 1.15, 1.85, -0.015))
    f.glass_panel(p, w - 0.95, d - 1.0, d)
    f.shower(scene, room, "back", w - 0.45, pal.steel)
    f.geyser(scene, room, "back", 0.55)
    f.vanity(
        scene,
        room,
        "left",
        d * 0.45,
        pal.cabinet if furnishing != "unfurnished" else (236, 234, 230),
        pal.counter,
    )
    f.wc(scene, room, "right", d * 0.4)
    scene.draw()
    return _finish(p, room)


def _balcony(size, rng: random.Random, pal: Palette, furnishing: str) -> Image.Image:
    room = Room(rng.uniform(3.0, 3.6), rng.uniform(1.5, 1.8), 2.8)
    w, d = room.width, room.depth
    p, scene = _start(size, room, "back", cam_x=w * 0.45, cam_z=-0.9, yaw=3, fov=74, eye=1.4)
    colours = wall_colours(pal.exterior, None, None)
    draw_walls(p, room, colours, pal.ceiling, "back")
    # Above the parapet: the open air, the neighbourhood.
    back = Wall(room, "back")
    quad = [p.camera.project(c) for c in back.picture(0, w, 1.0, room.height)]
    p.canvas.texture(quad, outside_view(rng, (900, 520)))
    draw_floor_tiles(p, room, mix(pal.floor, (200, 170, 140), 0.3), rng=rng, size=0.4)
    scene.box((0, 0, d - 0.12), (w, 1.0, d), pal.exterior, colours={"top": pal.exterior_trim})
    f.railing(scene, 0.0, w, d - 0.06, 1.0, 1.18, (60, 62, 66))
    for i, x in enumerate((0.45, w - 0.5, w * 0.55)):
        if i < 2 or furnishing != "unfurnished":
            f.plant(
                scene,
                x,
                d - 0.35,
                pot=(pal.accent, pal.accent2, pal.accent3)[i],
                rng=rng,
                tall=0.75 + 0.25 * (i == 0),
            )
    if furnishing == "full":
        f.chair(scene, w * 0.62, d * 0.5, pal.wood_dark, pal.accent2)
    else:
        f.drying_stand(
            scene,
            w * 0.25,
            w * 0.25 + 1.0,
            d * 0.4,
            pal.steel,
            [pal.accent, (236, 236, 230), pal.accent3],
        )
    scene.draw()
    return _finish(p, room)


# --- The building, from the road ---------------------------------------------------------------


def _building(size, rng: random.Random, pal: Palette, furnishing: str) -> Image.Image:
    width, height = size
    canvas = Canvas(size, (210, 226, 238))
    floors = rng.choice([3, 4])
    bw, bd, storey = rng.uniform(10.0, 12.0), 9.0, 3.05
    top = floors * storey
    camera = Camera.for_canvas(
        size, (bw * 0.3, 1.6, -(9.5 + floors * 2.6)), fov_degrees=64, yaw_degrees=16, horizon=0.72
    )
    p = Painter(canvas, camera, Light(direction=(0.75, -0.6, 0.55), ambient=0.78))
    scene = Scene(p)
    # Sky and ground.
    canvas.gradient(
        [(0, 0), (width, 0), (width, height), (0, height)],
        (0, 0),
        (0, height * 0.7),
        [(0, (150, 192, 226)), (1, (226, 236, 240))],
    )
    road = [(-30, 0, -18), (40, 0, -18), (40, 0, -3.2), (-30, 0, -3.2)]
    p.poly(road, (92, 94, 98))
    walk = [(-30, 0.15, -3.2), (40, 0.15, -3.2), (40, 0.15, -1.6), (-30, 0.15, -1.6)]
    p.poly(walk, (196, 190, 180))
    compound = [(-30, 0.15, -1.6), (40, 0.15, -1.6), (40, 0.15, 30), (-30, 0.15, 30)]
    p.poly(compound, (176, 168, 156))
    # The building: one box per floor, slabs between floors, windows and balconies on the front.
    paint, trim = pal.exterior, pal.exterior_trim
    for i in range(floors):
        y0 = i * storey
        scene.box((0, y0, 0), (bw, y0 + storey, bd), paint if i else shade(paint, 0.9))
        scene.box((-0.08, y0 + storey - 0.18, -0.12), (bw + 0.08, y0 + storey, bd + 0.08), trim)
        if i == 0:
            for x in (0.3, bw - 0.6):  # parking pillars
                scene.box((x, 0, -0.3), (x + 0.3, storey - 0.18, 0), shade(paint, 0.85))
            continue
        for k in range(3):
            x0 = 0.8 + k * (bw - 1.6) / 3
            _front_window(scene, x0 + 0.4, x0 + 2.1, y0 + 0.9, y0 + 2.2, trim)
        bx0, bx1 = bw * 0.36, bw * 0.64
        scene.box((bx0, y0 - 0.02, -1.2), (bx1, y0 + 0.12, 0), shade(trim, 1.05))
        f.railing(scene, bx0, bx1, -1.18, y0 + 0.12, y0 + 1.12, (58, 60, 64))
    scene.box((-0.1, top, -0.1), (bw + 0.1, top + 0.9, bd + 0.1), shade(paint, 1.04))
    scene.cylinder((bw * 0.72, top, bd * 0.5), 0.75, 1.3, (52, 60, 70))  # the water tank
    # The compound wall and the gate with the To-Let board.
    gate_x0, gate_x1 = bw * 0.38, bw * 0.38 + 3.4
    for x0, x1 in ((-1.0, gate_x0), (gate_x1, bw + 1.0)):
        scene.box(
            (x0, 0, -1.75),
            (x1, 1.35, -1.55),
            mix(paint, (200, 196, 190), 0.4),
            colours={"top": trim},
        )
    f.railing(scene, gate_x0, gate_x1, -1.65, 0.05, 1.5, (54, 56, 60))
    _tree(scene, rng, bw + 2.6, -0.6)
    scene.draw()
    _to_let_board(p, (gate_x0 + 0.5, 0.75, -1.72), (gate_x0 + 1.7, 1.35, -1.72))
    return canvas.image


def _front_window(scene: Scene, x0: float, x1: float, y0: float, y1: float, trim) -> None:
    scene.box((x0 - 0.08, y0 - 0.08, -0.06), (x1 + 0.08, y1 + 0.08, 0), trim)
    scene.box((x0, y0, -0.07), (x1, y1, -0.05), (88, 118, 140), edges=False)
    mid = (x0 + x1) / 2
    scene.box((mid - 0.03, y0, -0.08), (mid + 0.03, y1, -0.06), trim, edges=False)
    for k in range(1, 6):  # the grill
        x = x0 + (x1 - x0) * k / 6
        scene.box((x - 0.01, y0, -0.1), (x + 0.01, y1, -0.09), (60, 62, 66), edges=False)


def _tree(scene: Scene, rng: random.Random, x: float, z: float) -> None:
    scene.cylinder((x, 0, z), 0.18, 3.2, (112, 86, 62))
    seed = rng.random()

    def paint(p: Painter) -> None:
        local = random.Random(seed)  # noqa: S311 - drawing, not security
        for i in range(70):
            angle = local.uniform(0, math.tau)
            reach = local.uniform(0, 2.2)
            centre = (
                x + math.cos(angle) * reach,
                local.uniform(2.8, 6.2),
                z + math.sin(angle) * reach * 0.5,
            )
            cx, cy = p.camera.project(centre)
            r = p.px(local.uniform(0.45, 0.9), centre)
            colour = f.GREENS[i % len(f.GREENS)]
            if math.cos(angle) > 0.3:
                colour = lighten(colour, 0.1)
            p.canvas.ellipse((cx, cy), r, r * 0.8, colour)

    scene.add((x - 2.4, 2.4, z - 1.2), (x + 2.4, 6.6, z + 1.2), paint)


def _to_let_board(p: Painter, lo, hi) -> None:
    """The white board with red letters that gives the product its name, on the gate."""
    corners = [
        p.camera.project(c)
        for c in (
            (lo[0], hi[1], lo[2]),
            (hi[0], hi[1], lo[2]),
            (hi[0], lo[1], lo[2]),
            (lo[0], lo[1], lo[2]),
        )
    ]
    p.canvas.polygon(corners, (250, 250, 246))
    p.canvas.outline(corners, (180, 40, 36), max(2.0, (corners[1][0] - corners[0][0]) * 0.03))
    w = int(corners[1][0] - corners[0][0])
    h = int(corners[3][1] - corners[0][1])
    if w < 20 or h < 10:
        return
    sign = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(sign)
    font = bold_font(int(h * 0.5))
    left, top, right, bottom = draw.textbbox((0, 0), "TO-LET", font=font)
    draw.text(
        ((w - (right - left)) / 2 - left, (h - (bottom - top)) / 2 - top),
        "TO-LET",
        fill=(196, 34, 30, 255),
        font=font,
    )
    x, y = int(corners[0][0]), int(corners[0][1])
    p.canvas.image.paste(sign, (x, y), sign)


BUILDERS = {
    "building": _building,
    "living": _living,
    "bedroom": _bedroom,
    "kitchen": _kitchen,
    "bathroom": _bathroom,
    "balcony": _balcony,
}


def board_picture(
    phone_digits: str, *, seed: int, size: tuple[int, int] = (1600, 1200)
) -> Image.Image:
    """The To-Let board on a gate, as our team photographs it (staff only, never shown to
    seekers: it carries the number). A made-up number on a drawn board."""
    rng = random.Random(f"board:{seed}")  # noqa: S311 - drawing, not security
    pal = palette_for(seed)
    width, height = size
    canvas = Canvas(size, mix(pal.exterior, (120, 110, 96), 0.25))
    for y in range(0, height, 90):  # the wall's blocks
        shift = 60 if (y // 90) % 2 else 0
        for x in range(-shift, width, 180):
            tone = shade(canvas.image.getpixel((5, 5)), rng.uniform(0.92, 1.04))
            canvas.polygon(
                [(x + 3, y + 3), (x + 177, y + 3), (x + 177, y + 87), (x + 3, y + 87)], tone
            )
    x0, y0, x1, y1 = width * 0.16, height * 0.2, width * 0.84, height * 0.78
    canvas.polygon(
        [(x0 + 18, y0 + 22), (x1 + 18, y0 + 22), (x1 + 18, y1 + 22), (x0 + 18, y1 + 22)],
        (70, 64, 58),
    )
    canvas.polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], (250, 250, 246))
    canvas.outline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], (190, 36, 32), 14)
    draw = ImageDraw.Draw(canvas.image)
    for text, size_share, y_share in (("TO-LET", 0.2, 0.36), (phone_digits, 0.09, 0.62)):
        font = bold_font(int(height * size_share))
        left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
        x = (width - (right - left)) / 2 - left
        y = height * y_share - (bottom - top) / 2 - top
        draw.text((x, y), text, fill=(196, 34, 30), font=font)
    return stamp_badge(canvas.image)

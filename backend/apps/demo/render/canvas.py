"""Drawing on a big canvas. Pictures are drawn at twice their size and shrunk at the end, so every
edge comes out smooth. Here: colours, flat and gradient shapes, soft (blurred) shapes for shadows
and light, rounded corners, a picture laid onto any four-cornered shape, fonts and the DEMO badge.

Pillow only (ADR-0004: no numpy). Everything is deterministic: the same calls give the same pixels.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence
from functools import cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

Point = tuple[float, float]
RGB = tuple[int, int, int]
Stops = Sequence[tuple[float, RGB]]

WHITE: RGB = (255, 255, 255)
BLACK: RGB = (0, 0, 0)

# Fonts: the image has DejaVu (it comes with ffmpeg's packages); anything else falls back to
# Pillow's own font.
FONT_FOLDERS = (Path("/usr/share/fonts"), Path("/usr/local/share/fonts"))
_BOLD_FONTS = ("DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf", "NotoSans-Bold.ttf")


# --- Colours -----------------------------------------------------------------------------------


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def mix(a: RGB, b: RGB, t: float) -> RGB:
    """`a` at t=0, `b` at t=1."""
    t = clamp(t)
    return (
        round(a[0] + (b[0] - a[0]) * t),
        round(a[1] + (b[1] - a[1]) * t),
        round(a[2] + (b[2] - a[2]) * t),
    )


def shade(colour: RGB, factor: float) -> RGB:
    """Darker (< 1) or lighter (> 1); lighter colours move toward white, so they never clip."""
    if factor <= 1:
        return (round(colour[0] * factor), round(colour[1] * factor), round(colour[2] * factor))
    return mix(colour, WHITE, (factor - 1) * 1.6)


def lighten(colour: RGB, t: float) -> RGB:
    return mix(colour, WHITE, t)


def darken(colour: RGB, t: float) -> RGB:
    return mix(colour, BLACK, t)


def hex_rgb(value: str) -> RGB:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def colour_at(stops: Stops, t: float) -> RGB:
    """The colour at t (0..1) of a gradient given as (position, colour) stops."""
    t = clamp(t)
    if t <= stops[0][0]:
        return stops[0][1]
    for (t0, c0), (t1, c1) in itertools.pairwise(stops):
        if t <= t1:
            return mix(c0, c1, 0 if t1 == t0 else (t - t0) / (t1 - t0))
    return stops[-1][1]


# --- Shapes ------------------------------------------------------------------------------------


def bounds(points: Sequence[Point]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def rounded(points: Sequence[Point], radius: float, steps: int = 6) -> list[Point]:
    """The polygon with each corner replaced by a small curve (radius in pixels)."""
    count = len(points)
    if radius <= 0 or count < 3:
        return list(points)
    result: list[Point] = []
    for index in range(count):
        before, corner, after = points[index - 1], points[index], points[(index + 1) % count]
        to_before = math.dist(corner, before)
        to_after = math.dist(corner, after)
        r = min(radius, to_before / 2, to_after / 2)
        if r < 0.5:
            result.append(corner)
            continue
        start = _towards(corner, before, r / to_before)
        end = _towards(corner, after, r / to_after)
        for step in range(steps + 1):
            t = step / steps
            # A quadratic curve from `start` to `end`, pulled toward the corner.
            x = (1 - t) ** 2 * start[0] + 2 * (1 - t) * t * corner[0] + t**2 * end[0]
            y = (1 - t) ** 2 * start[1] + 2 * (1 - t) * t * corner[1] + t**2 * end[1]
            result.append((x, y))
    return result


def hull(points: Sequence[Point]) -> list[Point]:
    """Convex hull (Andrew's monotone chain), counter-clockwise."""
    unique = sorted(set(points))
    if len(unique) < 3:
        return unique

    def cross(o: Point, a: Point, b: Point) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[Point] = []
    for point in unique:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0:
            lower.pop()
        lower.append(point)
    upper: list[Point] = []
    for point in reversed(unique):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0:
            upper.pop()
        upper.append(point)
    return lower[:-1] + upper[:-1]


def ellipse_points(
    centre: Point, rx: float, ry: float, steps: int = 48, start: float = 0.0
) -> list[Point]:
    return [
        (
            centre[0] + rx * math.cos(start + 2 * math.pi * i / steps),
            centre[1] + ry * math.sin(start + 2 * math.pi * i / steps),
        )
        for i in range(steps)
    ]


def _towards(a: Point, b: Point, t: float) -> Point:
    return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t


# --- The canvas --------------------------------------------------------------------------------


class Canvas:
    """An RGB picture with drawing helpers. Coordinates are canvas pixels (floats are fine)."""

    def __init__(self, size: tuple[int, int], background: RGB = WHITE) -> None:
        self.image = Image.new("RGB", size, background)
        self.draw = ImageDraw.Draw(self.image)
        self.width, self.height = size

    # Flat shapes.

    def polygon(self, points: Sequence[Point], fill: RGB, *, radius: float = 0) -> None:
        if len(points) < 3:
            return
        self.draw.polygon(rounded(points, radius) if radius else list(points), fill=fill)

    def outline(self, points: Sequence[Point], colour: RGB, width: float) -> None:
        if len(points) < 2:
            return
        ring = [*points, points[0]]
        self.draw.line(ring, fill=colour, width=max(1, round(width)), joint="curve")

    def line(self, points: Sequence[Point], colour: RGB, width: float) -> None:
        if len(points) >= 2:
            self.draw.line(list(points), fill=colour, width=max(1, round(width)), joint="curve")

    def ellipse(self, centre: Point, rx: float, ry: float, fill: RGB) -> None:
        x, y = centre
        if rx > 0 and ry > 0:
            self.draw.ellipse((x - rx, y - ry, x + rx, y + ry), fill=fill)

    # Gradients: computed on a coarse grid, then smoothly enlarged (linear colour changes stay
    # exact when enlarged bilinearly), so even a whole wall costs a few milliseconds.

    def gradient(
        self, points: Sequence[Point], start: Point, end: Point, stops: Stops, *, radius: float = 0
    ) -> None:
        """Fill the polygon with a linear gradient: stops[0] at `start`, stops[-1] at `end`."""
        dx, dy = end[0] - start[0], end[1] - start[1]
        length2 = dx * dx + dy * dy or 1.0

        def at(x: float, y: float) -> RGB:
            return colour_at(stops, ((x - start[0]) * dx + (y - start[1]) * dy) / length2)

        self._fill_with(points, at, radius=radius)

    def radial(
        self,
        points: Sequence[Point],
        centre: Point,
        radii: tuple[float, float],
        stops: Stops,
        *,
        radius: float = 0,
    ) -> None:
        """Fill the polygon with an elliptic gradient: stops[0] at the centre, stops[-1] at the
        rim (and beyond)."""
        rx, ry = max(radii[0], 1e-6), max(radii[1], 1e-6)

        def at(x: float, y: float) -> RGB:
            return colour_at(stops, math.hypot((x - centre[0]) / rx, (y - centre[1]) / ry))

        self._fill_with(points, at, radius=radius)

    def overlay(
        self,
        points: Sequence[Point],
        start: Point,
        end: Point,
        colour: RGB,
        opacities: tuple[float, float],
    ) -> None:
        """Lay `colour` over the polygon, see-through from opacities[0] at `start` to
        opacities[1] at `end` (light falling off, shade gathering in a corner)."""
        box = self._box(points)
        if box is None:
            return
        x0, y0, x1, y1 = box
        width, height = x1 - x0, y1 - y0
        dx, dy = end[0] - start[0], end[1] - start[1]
        length2 = dx * dx + dy * dy or 1.0
        a0, a1 = opacities
        cell = 24
        grid_w, grid_h = max(2, math.ceil(width / cell) + 1), max(2, math.ceil(height / cell) + 1)
        step_x, step_y = width / (grid_w - 1), height / (grid_h - 1)
        data = bytearray()
        for gy in range(grid_h):
            y = y0 + gy * step_y
            for gx in range(grid_w):
                t = clamp(((x0 + gx * step_x - start[0]) * dx + (y - start[1]) * dy) / length2)
                data.append(round(255 * clamp(a0 + (a1 - a0) * t)))
        small = Image.frombytes("L", (grid_w, grid_h), bytes(data))
        alpha = small.resize(
            (width, height),
            Image.Resampling.BILINEAR,
            box=(0.5, 0.5, grid_w - 0.5, grid_h - 0.5),
        )
        mask = Image.new("L", (width, height), 0)
        ImageDraw.Draw(mask).polygon([(x - x0, y - y0) for x, y in points], fill=255)
        self.image.paste(colour, (x0, y0, x1, y1), ImageChops.multiply(mask, alpha))

    def _fill_with(self, points: Sequence[Point], colour_of, *, radius: float = 0) -> None:
        box = self._box(points)
        if box is None:
            return
        x0, y0, x1, y1 = box
        width, height = x1 - x0, y1 - y0
        cell = 24
        grid_w, grid_h = max(2, math.ceil(width / cell) + 1), max(2, math.ceil(height / cell) + 1)
        step_x, step_y = width / (grid_w - 1), height / (grid_h - 1)
        data = bytearray()
        for gy in range(grid_h):
            y = y0 + gy * step_y
            for gx in range(grid_w):
                data.extend(colour_of(x0 + gx * step_x, y))
        small = Image.frombytes("RGB", (grid_w, grid_h), bytes(data))
        # Grid points sit on the box's edges, so enlarge from their centres to the box edges.
        fill = small.resize(
            (width, height),
            Image.Resampling.BILINEAR,
            box=(0.5, 0.5, grid_w - 0.5, grid_h - 0.5),
        )
        mask = Image.new("L", (width, height), 0)
        shape = [(x - x0, y - y0) for x, y in points]
        ImageDraw.Draw(mask).polygon(rounded(shape, radius) if radius else shape, fill=255)
        self.image.paste(fill, (x0, y0), mask)

    # Soft shapes: drawn small, blurred, enlarged and blended in. Shadows, light, glows.

    def soft(
        self,
        polygons: Sequence[Sequence[Point]],
        colour: RGB,
        *,
        blur: float,
        opacity: float,
        lines: Sequence[tuple[Sequence[Point], float]] = (),
        ellipses: Sequence[tuple[Point, float, float]] = (),
    ) -> None:
        everything: list[Point] = [p for polygon in polygons for p in polygon]
        everything += [p for line, _ in lines for p in line]
        for (x, y), rx, ry in ellipses:
            everything += [(x - rx, y - ry), (x + rx, y + ry)]
        if not everything or opacity <= 0:
            return
        pad = blur * 2.5 + 2
        x0, y0, x1, y1 = bounds(everything)
        box = self._clip_box(x0 - pad, y0 - pad, x1 + pad, y1 + pad)
        if box is None:
            return
        bx0, by0, bx1, by1 = box
        width, height = bx1 - bx0, by1 - by0
        reduce = max(1, min(8, int(blur / 3)))
        small_w, small_h = max(1, math.ceil(width / reduce)), max(1, math.ceil(height / reduce))
        sx, sy = small_w / width, small_h / height
        mask = Image.new("L", (small_w, small_h), 0)
        draw = ImageDraw.Draw(mask)
        for polygon in polygons:
            if len(polygon) >= 3:
                draw.polygon([((x - bx0) * sx, (y - by0) * sy) for x, y in polygon], fill=255)
        for line, line_width in lines:
            draw.line(
                [((x - bx0) * sx, (y - by0) * sy) for x, y in line],
                fill=255,
                width=max(1, round(line_width * sx)),
                joint="curve",
            )
        for (x, y), rx, ry in ellipses:
            cx, cy = (x - bx0) * sx, (y - by0) * sy
            draw.ellipse((cx - rx * sx, cy - ry * sy, cx + rx * sx, cy + ry * sy), fill=255)
        if blur > 0:
            mask = mask.filter(ImageFilter.GaussianBlur(blur * sx))
        mask = mask.resize((width, height), Image.Resampling.BILINEAR)
        if opacity < 1:
            mask = mask.point([round(v * opacity) for v in range(256)])
        self.image.paste(colour, (bx0, by0, bx1, by1), mask)

    # A picture laid onto any four-cornered shape (perspective): art, screens, rugs, boards.

    def texture(self, quad: Sequence[Point], picture: Image.Image, *, opacity: float = 1) -> None:
        """`quad` = where the picture's top-left, top-right, bottom-right and bottom-left
        corners go."""
        box = self._box(quad)
        if box is None:
            return
        x0, y0, x1, y1 = box
        width, height = x1 - x0, y1 - y0
        target = [(x - x0, y - y0) for x, y in quad]
        w, h = picture.size
        try:
            coefficients = perspective_coefficients(target, [(0, 0), (w, 0), (w, h), (0, h)])
        except ZeroDivisionError:
            return  # a degenerate (edge-on) shape: nothing to see
        warped = picture.transform(
            (width, height),
            Image.Transform.PERSPECTIVE,
            coefficients,
            resample=Image.Resampling.BICUBIC,
        )
        mask = Image.new("L", (width, height), 0)
        ImageDraw.Draw(mask).polygon(target, fill=round(255 * clamp(opacity)))
        if warped.mode == "RGBA":
            mask = ImageChops.multiply(mask, warped.getchannel("A"))
            warped = warped.convert("RGB")
        self.image.paste(warped, (x0, y0), mask)

    # Helpers.

    def _box(self, points: Sequence[Point]) -> tuple[int, int, int, int] | None:
        if len(points) < 3:
            return None
        return self._clip_box(*bounds(points))

    def _clip_box(
        self, x0: float, y0: float, x1: float, y1: float
    ) -> tuple[int, int, int, int] | None:
        left, top = max(0, math.floor(x0)), max(0, math.floor(y0))
        right, bottom = min(self.width, math.ceil(x1) + 1), min(self.height, math.ceil(y1) + 1)
        if right - left < 1 or bottom - top < 1:
            return None
        return left, top, right, bottom


def perspective_coefficients(target: Sequence[Point], source: Sequence[Point]) -> tuple[float, ...]:
    """The 8 numbers Pillow's PERSPECTIVE transform needs to map each `target` point (in the
    output) back to its `source` point (in the input picture)."""
    rows: list[list[float]] = []
    for (x, y), (u, v) in zip(target, source, strict=True):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y, u])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y, v])
    return tuple(_solve(rows))


def _solve(rows: list[list[float]]) -> list[float]:
    """Gaussian elimination with partial pivoting on an n x (n+1) augmented matrix."""
    size = len(rows)
    for col in range(size):
        pivot = max(range(col, size), key=lambda r: abs(rows[r][col]))
        if abs(rows[pivot][col]) < 1e-12:
            raise ZeroDivisionError("singular")
        rows[col], rows[pivot] = rows[pivot], rows[col]
        for row in range(col + 1, size):
            factor = rows[row][col] / rows[col][col]
            if factor:
                for k in range(col, size + 1):
                    rows[row][k] -= factor * rows[col][k]
    result = [0.0] * size
    for row in range(size - 1, -1, -1):
        total = rows[row][size] - sum(rows[row][k] * result[k] for k in range(row + 1, size))
        result[row] = total / rows[row][row]
    return result


# --- Text --------------------------------------------------------------------------------------


@cache
def bold_font_path() -> str | None:
    for folder in FONT_FOLDERS:
        if not folder.is_dir():
            continue
        for name in _BOLD_FONTS:
            found = sorted(folder.rglob(name))
            if found:
                return str(found[0])
    return None


def bold_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = bold_font_path()
    if path is not None:
        return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def spaced_text(
    draw: ImageDraw.ImageDraw,
    position: Point,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fill: tuple[int, ...],
    spacing: float,
) -> None:
    """Text with extra space between the letters, its top-left corner at `position`."""
    x, y = position
    for letter in text:
        draw.text((x, y), letter, font=font, fill=fill)
        x += draw.textlength(letter, font=font) + spacing


def text_width(text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, spacing: float):
    draw = ImageDraw.Draw(Image.new("L", (1, 1)))
    return sum(draw.textlength(letter, font=font) for letter in text) + spacing * (len(text) - 1)


# --- The DEMO badge ----------------------------------------------------------------------------

BADGE_TEXT = "DEMO"
BADGE_FILL = (24, 26, 31, 196)  # a dark, slightly see-through pill
BADGE_INK = (255, 255, 255, 255)
BADGE_DOT = (242, 169, 59, 255)  # a small amber dot before the word


@cache
def demo_badge(height: int) -> Image.Image:
    """The DEMO mark (RGBA), `height` pixels tall: a rounded pill with a dot and the word. Drawn
    four times bigger and shrunk, so its edges are smooth at any size."""
    scale = 4
    h = height * scale
    font = bold_font(round(h * 0.46))
    spacing = h * 0.07
    word = text_width(BADGE_TEXT, font, spacing)
    dot = h * 0.2
    pad = h * 0.42
    w = round(pad + dot + h * 0.2 + word + pad)
    big = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(big)
    draw.rounded_rectangle((0, 0, w - 1, h - 1), radius=h / 2, fill=BADGE_FILL)
    cy = h / 2
    draw.ellipse((pad, cy - dot / 2, pad + dot, cy + dot / 2), fill=BADGE_DOT)
    left, top, _, bottom = draw.textbbox((0, 0), BADGE_TEXT, font=font)
    text_y = cy - (top + bottom) / 2
    spaced_text(draw, (pad + dot + h * 0.2 - left, text_y), BADGE_TEXT, font, BADGE_INK, spacing)
    return big.resize((max(1, round(w / scale)), height), Image.Resampling.LANCZOS)


def badge_box(size: tuple[int, int]) -> tuple[int, int, int, int]:
    """Where the badge goes on a picture of this size: the top-left corner, low enough to stay in
    view when a page crops the picture to 16:10 (cards) or 3:2 (the phone's photo strip)."""
    width, height = size
    badge = demo_badge(badge_height(size))
    x = round(min(width, height) * 0.03)
    y = round(height * 0.1) if width > height else round(min(width, height) * 0.045)
    return x, y, x + badge.width, y + badge.height


def badge_height(size: tuple[int, int]) -> int:
    return max(12, round(min(size) * 0.042))


def stamp_badge(picture: Image.Image) -> Image.Image:
    """The picture with the DEMO badge on it (RGB in, RGB out)."""
    badge = demo_badge(badge_height(picture.size))
    x, y, _, _ = badge_box(picture.size)
    stamped = picture.convert("RGB")
    stamped.paste(badge.convert("RGB"), (x, y), badge.getchannel("A"))
    return stamped

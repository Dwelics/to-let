"""Colours of a demo home, chosen by its seed: warm Indian homes (cream, terracotta, teal,
mustard, sage), soft and never loud. One palette per home, so its rooms belong together."""

from __future__ import annotations

import random
from dataclasses import dataclass, replace

from apps.demo.render.canvas import RGB, hex_rgb, mix


@dataclass(frozen=True)
class Palette:
    name: str
    wall: RGB  # most walls
    accent_wall: RGB  # one wall per room may wear this
    accent: RGB  # cushions, art, a chair
    accent2: RGB
    accent3: RGB
    fabric: RGB  # sofa, armchair
    bedding: RGB  # bed cover
    wood: RGB  # furniture
    wood_dark: RGB  # doors, frames, legs
    cabinet: RGB  # kitchen and wardrobe shutters
    floor: RGB  # vitrified tiles
    floor_kind: str  # "tiles" or "wood" in bedrooms; living rooms and kitchens keep tiles
    counter: RGB  # granite kitchen top
    bath_tile: RGB
    bath_accent: RGB
    exterior: RGB  # outside paint
    exterior_trim: RGB
    ceiling: RGB = (247, 245, 240)
    trim: RGB = (246, 244, 238)  # window frames, switch plates
    steel: RGB = (186, 190, 194)
    dark: RGB = (38, 40, 44)  # TV, hob, handles


_PALETTES = (
    Palette(
        name="terracotta",
        wall=hex_rgb("#f1e8da"),
        accent_wall=hex_rgb("#d9a58a"),
        accent=hex_rgb("#c0603f"),
        accent2=hex_rgb("#e0aa45"),
        accent3=hex_rgb("#3f7f7a"),
        fabric=hex_rgb("#d8ccb9"),
        bedding=hex_rgb("#e9dfcf"),
        wood=hex_rgb("#9b6a43"),
        wood_dark=hex_rgb("#6e4a30"),
        cabinet=hex_rgb("#ede5d8"),
        floor=hex_rgb("#e6ddcf"),
        floor_kind="tiles",
        counter=hex_rgb("#3b3735"),
        bath_tile=hex_rgb("#ece6dc"),
        bath_accent=hex_rgb("#c98468"),
        exterior=hex_rgb("#efe3cf"),
        exterior_trim=hex_rgb("#b8674a"),
    ),
    Palette(
        name="teal",
        wall=hex_rgb("#f3eee4"),
        accent_wall=hex_rgb("#7fa9a5"),
        accent=hex_rgb("#2f6f73"),
        accent2=hex_rgb("#d9a441"),
        accent3=hex_rgb("#c46a4a"),
        fabric=hex_rgb("#5f8f8c"),
        bedding=hex_rgb("#eef0ea"),
        wood=hex_rgb("#8a5d3b"),
        wood_dark=hex_rgb("#5a3d28"),
        cabinet=hex_rgb("#3f7a7a"),
        floor=hex_rgb("#e9e2d6"),
        floor_kind="wood",
        counter=hex_rgb("#2f3133"),
        bath_tile=hex_rgb("#e6ecea"),
        bath_accent=hex_rgb("#5f9a96"),
        exterior=hex_rgb("#f2ead8"),
        exterior_trim=hex_rgb("#3f7a76"),
    ),
    Palette(
        name="sage",
        wall=hex_rgb("#f0eee5"),
        accent_wall=hex_rgb("#b5c3a6"),
        accent=hex_rgb("#7d9470"),
        accent2=hex_rgb("#d7b56d"),
        accent3=hex_rgb("#b86f55"),
        fabric=hex_rgb("#cfccc3"),
        bedding=hex_rgb("#f1efe8"),
        wood=hex_rgb("#c39a68"),
        wood_dark=hex_rgb("#7c5a3a"),
        cabinet=hex_rgb("#9db08e"),
        floor=hex_rgb("#dedad1"),
        floor_kind="wood",
        counter=hex_rgb("#45423f"),
        bath_tile=hex_rgb("#e9ebe4"),
        bath_accent=hex_rgb("#93a985"),
        exterior=hex_rgb("#ebe8da"),
        exterior_trim=hex_rgb("#7d9470"),
    ),
    Palette(
        name="mustard",
        wall=hex_rgb("#f4ecdd"),
        accent_wall=hex_rgb("#e3bd6c"),
        accent=hex_rgb("#d39b2c"),
        accent2=hex_rgb("#3d6e78"),
        accent3=hex_rgb("#b9583c"),
        fabric=hex_rgb("#6f7378"),
        bedding=hex_rgb("#f3eadb"),
        wood=hex_rgb("#a7744a"),
        wood_dark=hex_rgb("#6b4529"),
        cabinet=hex_rgb("#f1e9dc"),
        floor=hex_rgb("#e3d8c5"),
        floor_kind="tiles",
        counter=hex_rgb("#2e2c2b"),
        bath_tile=hex_rgb("#f0ebe1"),
        bath_accent=hex_rgb("#d7a646"),
        exterior=hex_rgb("#f3e2b8"),
        exterior_trim=hex_rgb("#8c5a3a"),
    ),
    Palette(
        name="indigo",
        wall=hex_rgb("#f2efe8"),
        accent_wall=hex_rgb("#9aa8c4"),
        accent=hex_rgb("#3d4f86"),
        accent2=hex_rgb("#d08b4f"),
        accent3=hex_rgb("#e1c27a"),
        fabric=hex_rgb("#e4ddd0"),
        bedding=hex_rgb("#e9ecf2"),
        wood=hex_rgb("#93633f"),
        wood_dark=hex_rgb("#5c3f2a"),
        cabinet=hex_rgb("#46598c"),
        floor=hex_rgb("#e4e0d8"),
        floor_kind="tiles",
        counter=hex_rgb("#34322f"),
        bath_tile=hex_rgb("#e8ebf0"),
        bath_accent=hex_rgb("#6f80aa"),
        exterior=hex_rgb("#eae6dc"),
        exterior_trim=hex_rgb("#4a5c8c"),
    ),
    Palette(
        name="rose",
        wall=hex_rgb("#f4ece6"),
        accent_wall=hex_rgb("#e2b8aa"),
        accent=hex_rgb("#c4796a"),
        accent2=hex_rgb("#7d9a8c"),
        accent3=hex_rgb("#d9b26a"),
        fabric=hex_rgb("#e2d5c6"),
        bedding=hex_rgb("#f3e8e2"),
        wood=hex_rgb("#b68559"),
        wood_dark=hex_rgb("#74503a"),
        cabinet=hex_rgb("#f2ebe4"),
        floor=hex_rgb("#e8e0d6"),
        floor_kind="wood",
        counter=hex_rgb("#4a4542"),
        bath_tile=hex_rgb("#f1e9e4"),
        bath_accent=hex_rgb("#cf9688"),
        exterior=hex_rgb("#f1e1d6"),
        exterior_trim=hex_rgb("#a9655a"),
    ),
    Palette(
        name="forest",
        wall=hex_rgb("#f1ede3"),
        accent_wall=hex_rgb("#7f9c88"),
        accent=hex_rgb("#33604c"),
        accent2=hex_rgb("#c98c45"),
        accent3=hex_rgb("#d9c7a0"),
        fabric=hex_rgb("#b98a5e"),
        bedding=hex_rgb("#efebe1"),
        wood=hex_rgb("#7e5434"),
        wood_dark=hex_rgb("#4f3522"),
        cabinet=hex_rgb("#e9e3d6"),
        floor=hex_rgb("#ddd5c6"),
        floor_kind="tiles",
        counter=hex_rgb("#2c2e2c"),
        bath_tile=hex_rgb("#e7e9e2"),
        bath_accent=hex_rgb("#4f7a63"),
        exterior=hex_rgb("#e9e4d3"),
        exterior_trim=hex_rgb("#3f6a55"),
    ),
)

# Greens for plants, terracotta and glazed pots.
LEAF_DARK: RGB = hex_rgb("#2f5e3a")
LEAF: RGB = hex_rgb("#4c8a4f")
LEAF_LIGHT: RGB = hex_rgb("#79b064")
POTS: tuple[RGB, ...] = (
    hex_rgb("#c06a45"),
    hex_rgb("#efeae0"),
    hex_rgb("#3b3f43"),
    hex_rgb("#d7a95b"),
)


def palette_for(seed: int) -> Palette:
    """The palette of a home: one of the hand-picked sets, nudged a little by the seed so no two
    homes are quite the same."""
    rng = random.Random(seed * 7919 + 17)  # noqa: S311 - colours, not security
    base = _PALETTES[seed % len(_PALETTES)]
    nudged = {
        name: _nudge(getattr(base, name), rng)
        for name in ("wall", "accent_wall", "fabric", "bedding", "wood", "floor", "exterior")
    }
    return replace(base, **nudged)


def _nudge(colour: RGB, rng: random.Random) -> RGB:
    target = (rng.randint(0, 255), rng.randint(0, 255), rng.randint(0, 255))
    return mix(colour, target, rng.uniform(0.0, 0.05))

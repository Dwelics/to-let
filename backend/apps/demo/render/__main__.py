"""Draw sample demo homes to look at:  python -m apps.demo.render <out_dir> [--homes N] [--clips]"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

from apps.demo.render import FURNISHING, HomeSpec, render_home


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--homes", type=int, default=3)
    parser.add_argument("--clips", action="store_true")
    parser.add_argument("--first-seed", type=int, default=1)
    args = parser.parse_args()
    for n in range(args.homes):
        seed = args.first_seed + n
        spec = HomeSpec(
            seed=seed, bhk=1 + n % 3, furnishing=FURNISHING[n % 3], with_clip=args.clips
        )
        start = time.monotonic()
        done = render_home(spec, args.out / f"home-{seed:02d}")
        print(
            f"home {seed}: {len(done.photos)} photos{' + clip' if done.clip else ''} "
            f"in {time.monotonic() - start:.1f} s"
        )


if __name__ == "__main__":
    main()

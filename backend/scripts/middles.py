"""Write the point inside each structure that `lumen.center(id)` gives an animation.

Free: it reads the model and the centre lines, and calls nothing. Run it again whenever
`export_region.py` has written a new model. Run from backend/ with the venv active:

    python -m scripts.middles            # writes assets/regions/heart/middles.json
    python -m scripts.middles --show     # prints what it would write, and writes nothing

For each structure it prints how the point was found (app/middles.py says what the words
mean) and how far it is from the middle of the structure's box.
"""

import argparse
import sys

import numpy as np

from app.middles import middle_of, write
from app.region import get_region


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--region", default="heart")
    parser.add_argument("--show", action="store_true", help="print the middles and write nothing")
    args = parser.parse_args(argv)
    region = get_region(args.region)
    moved = 0
    for structure_id in region.shapes.ids:
        point, how = middle_of(region, structure_id)
        box_middle = np.asarray(region.shapes.meshes[structure_id].bounds, dtype=float).mean(axis=0)
        away = float(np.linalg.norm(point - box_middle)) * 1000
        moved += how != "box"
        print(f"{how:8} {away:6.1f} mm from its box's middle  {structure_id}")
    print(f"\n{moved} of {len(region.shapes.ids)} structures have a middle that is not the middle of their box.")
    if not args.show:
        print(f"Written to {write(region)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Render the Navier–Stokes 2D card from its Kármán–Trefftz solver.

    MPLCONFIGDIR=/tmp/minervamesh-mpl python scripts/render_minervamesh_airfoil_cards.py

Uses NumPy, SciPy, Matplotlib and Pillow. Updates the three Quad5 card thumbnails, menu metadata and default preview.
The Vorticity card is not changed.
"""
import asyncio
import importlib.util
from io import BytesIO
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image
from matplotlib.backends.backend_agg import FigureCanvasAgg


APP = Path(__file__).resolve().parents[1]/"content/education/minervamesh/app"
BASE = APP/"simulations/mef/escoamento-fluido-2d"
sys.path.insert(0, str(BASE))

GEOMETRY = dict(L=4., H=1., cx=2., cy=.5, chord=.85, thickness=.12,
                camber=.06, incidence=8., trailing_angle=12., geo_type="karman-trefftz")


def load(name):
    spec = importlib.util.spec_from_file_location(name, BASE/name/"simulation.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def thumbnails(fig, raw, axes, controls):
    """Crop the same physical region from each displayed field, preserving scale."""
    img = Image.open(BytesIO(raw)).convert("RGB")
    width, height = img.size
    result = []
    for ax in axes:
        # A 16:9 close-up leaves space around both tips and keeps the mesh visible.
        (x0, y0), (x1, y1) = ax.transData.transform([[1.2, .05], [2.8, .95]])
        box = (round(x0), round(height-y1), round(x1), round(height-y0))
        crop = img.crop(box).resize((768, 432), Image.Resampling.LANCZOS)
        result.append((crop, dict(set={k: str(v) for k, v in controls.items()},
                                 x=round(x0/width, 6), y=round(1-y1/height, 6),
                                 w=round((x1-x0)/width, 6), h=round((y1-y0)/height, 6))))
    return result


async def quad5():
    module = load("navier-stokes-quad5")
    controls = dict(GEOMETRY, scenario="obstruction", Re=100., dt=.05,
                    total_steps=200, steps_per_frame=200)
    captured = []
    preview = []
    original = FigureCanvasAgg.print_png

    def capture(canvas, output, *args, **kwargs):
        buffer = BytesIO()
        original(canvas, buffer, *args, **kwargs)
        preview[:] = [buffer.getvalue()]
        # The solver writes its initial and final frames; retain only the last.
        # Force histories and color bars are axes too; select field maps.
        fields = [ax for ax in canvas.figure.axes if ax.images]
        captured[:] = thumbnails(canvas.figure, buffer.getvalue(),
                                 [fields[i] for i in (0, 1, 3)], controls)

    FigureCanvasAgg.print_png = capture
    try:
        # save_dir triggers the existing plot path; capture avoids writing full figures.
        result = await module.solve_navier_stokes(dict(controls, formato="png", save_dir=APP/"assets/thumbs"))
        assert np.isfinite(result["pressure"]).all()
        assert result["metrics"]["div_weak_inf"] < 1e-9
    finally:
        FigureCanvasAgg.print_png = original
    return captured, preview[0]


async def main():
    # Finish the numerical run before changing any card asset.
    images, preview = await quad5()
    rendered = {"navier-stokes-quad5": images}
    menu_path = APP/"assets/menu.json"
    text = menu_path.read_text()
    menu = json.loads(text)
    for name, images in rendered.items():
        item = next(m for m in menu["modules"] if m["id"] == name)
        item["thumbs"] = [metadata for _, metadata in images]
        item["scheme"] = dict(scenario="obstruction", geometry="karman-trefftz", profileScale=2.2)
        # Preserve the catalogue's compact formatting and unrelated entries.
        start = text.index('{"id": "'+name+'"')
        _, size = json.JSONDecoder().raw_decode(text[start:])
        replacement = json.dumps(item, ensure_ascii=False).replace(', "thumbs":', ',\n     "thumbs":')
        text = text[:start] + replacement + text[start+size:]
        for i, (img, _) in enumerate(images, 1):
            img.save(APP/f"assets/thumbs/{name}-{i}.webp", quality=94, method=5)
        print(f"{name}: three airfoil thumbnails rendered", flush=True)
    json.loads(text)
    menu_path.write_text(text)
    (APP/"assets/thumbs/navier-stokes-quad5.png").write_bytes(preview)


if __name__ == "__main__":
    asyncio.run(main())

"""Kármán–Trefftz geometry shared by the planar Navier–Stokes solvers and preview."""

import numpy as np
from scipy.optimize import minimize_scalar


class KarmanTrefftz:
    """Map the generating circle to a profile with its chord midpoint at (cx, cy)."""

    def __init__(self, params):
        eps = params.get("thickness", 0.10)
        mu = params.get("camber", 0.04)
        angle = params.get("trailing_angle", 12.0)
        alpha = params.get("incidence", 4.0)
        if not (0.03 <= eps <= 0.25 and -0.15 <= mu <= 0.15 and 0 <= angle <= 35 and -25 <= alpha <= 25):
            raise ValueError(
                "Use ε entre 0.03 e 0.25, μ entre −0.15 e 0.15, abertura entre 0° e 35° e incidência entre −25° e 25°."
            )
        L, H = params.get("L", 4.0), params.get("H", 1.0)
        cx, cy = params.get("cx", L / 2), params.get("cy", H / 2)
        chord = params.get("chord", 0.65 * H)
        if not (np.isfinite([L, H, cx, cy, chord]).all() and 0 < cx < L and 0 < cy < H and chord > 0):
            raise ValueError("O centro da corda deve estar dentro do canal e a corda deve ser positiva.")

        self.center = complex(-eps, mu)
        self.n = 2 - angle / 180
        # The nose is the point farthest from the trailing edge. Align the chord
        # with +x before rotating it nose-up for positive incidence.
        self.nose_angle = minimize_scalar(
            lambda t: -abs(self._map(np.exp(1j * t)) - self.n),
            bounds=(np.pi / 2, 3 * np.pi / 2),
            method="bounded",
            options={"xatol": 1e-12},
        ).x
        nose = self._map(np.exp(1j * self.nose_angle))
        self.scale = chord * np.exp(-1j * np.deg2rad(alpha)) / (self.n - nose)
        self.offset = complex(cx, cy) - self.scale * (self.n + nose) / 2

    def _map(self, circle):
        zeta = self.center + (1 - self.center) * circle
        power = ((zeta - 1) / (zeta + 1)) ** self.n
        return self.n * (1 + power) / (1 - power)

    def physical(self, circle):
        return self.offset + self.scale * self._map(circle)


def bind_airfoil_preview():
    """Use the solver's mapping for both the parameter preview and domain sketch."""
    from pyodide.ffi.wrappers import add_event_listener
    from pyscript import document

    def redraw(event=None):
        if document.getElementById("geo_type").value != "karman-trefftz":
            return
        keys = ("L", "H", "cx", "cy", "chord", "thickness", "camber", "incidence", "trailing_angle")
        try:
            p = {key: float(document.getElementById(key).value) for key in keys}
            profile = KarmanTrefftz(p)
            z = profile.physical(np.exp(1j * np.linspace(0, 2 * np.pi, 145, endpoint=False)))
            z = (z - complex(p["cx"], p["cy"])) / p["chord"]
            path = "M" + " ".join(f"{x:.6f},{-y:.6f}" for x, y in zip(z.real, z.imag)) + "Z"
        except ValueError:
            path = ""
        for el in document.querySelectorAll("[data-airfoil-path]"):
            el.setAttribute("d", path)
            box = el.getAttribute("data-airfoil-path")
            if path and box:
                x, y, w, h = map(float, box.split())
                dx, dy = w / p["L"], h / p["H"]
                scale = min(dx, dy) * p["chord"]
                el.setAttribute(
                    "transform", f"translate({x + dx * p['cx']} {y + h - dy * p['cy']}) scale({scale})"
                )

    app = document.getElementById("mm-app")
    add_event_listener(app, "input", redraw)
    add_event_listener(app, "change", redraw)
    redraw()

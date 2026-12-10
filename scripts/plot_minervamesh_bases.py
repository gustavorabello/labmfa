"""Rebuild the nodal basis surfaces shown in MinervaMesh's 2D FEM modules."""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.tri as mtri
import numpy as np
from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm


DEST = Path(__file__).resolve().parents[1] / "content/education/minervamesh/app/assets/fem-surfaces"
TRIANGLE = ((0, 0), (1, 0), (0, 1))
CORNERS = ((-1, -1), (1, -1), (1, 1), (-1, 1))
COLORS = LinearSegmentedColormap.from_list("basis", ["#bb5929", "#e8f0f2", "#70b3ce", "#17608b"])
SCALE = TwoSlopeNorm(vmin=-0.125, vcenter=0, vmax=1)
GRID = dict(color="#244d67", alpha=.47, linewidth=.5, clip_on=False, zorder=3)


def basis_values(family, xi, eta):
    if family == "p1":
        return (1 - xi - eta, xi, eta)
    pressure = [(1 + a*xi)*(1 + b*eta)/4 for a, b in CORNERS]
    if family == "q1":
        return pressure
    if family == "quad5":
        bubble = (1 - xi**2)*(1 - eta**2)
        return [q - bubble/4 for q in pressure] + [bubble]
    raise ValueError(f"Unknown basis: {family}")


def plot_family(family):
    is_triangle = family == "p1"
    lower = 0 if is_triangle else -1
    axis = np.linspace(lower, 1, 33)
    xi, eta = np.meshgrid(axis, axis)
    nodes = TRIANGLE if is_triangle else CORNERS
    if family == "quad5":
        nodes = (*CORNERS, (0, 0))
    if is_triangle:
        inside = xi + eta <= 1
        xi, eta = xi[inside], eta[inside]
        mesh = mtri.Triangulation(xi, eta)

    for i, (values, node) in enumerate(zip(basis_values(family, xi, eta), nodes), 1):
        fig = plt.figure(figsize=(3.15, 2.6))
        ax = fig.add_subplot(projection="3d", computed_zorder=False)
        ax.set_proj_type("ortho")
        ax.view_init(elev=48, azim=-55)
        ax.set_box_aspect((1, 1, 0.88), zoom=0.99)

        if is_triangle:
            # Clip to the reference simplex before triangulating its planar graph.
            surface = ax.plot_trisurf(mesh, values, cmap=COLORS, norm=SCALE,
                                      shade=False, linewidth=0, antialiased=False, clip_on=False, zorder=2)
            surface.set_edgecolor("face")
            for c in np.linspace(0, 1, 7):
                for x, y in (([c, c], [0, 1-c]), ([0, 1-c], [c, c]), ([0, c], [c, 0])):
                    heights = basis_values(family, np.array(x), np.array(y))[i-1]
                    ax.plot(x, y, heights, **GRID)
        else:
            ax.plot_surface(xi, eta, values, cmap=COLORS, norm=SCALE, shade=False,
                            linewidth=0, antialiased=False, clip_on=False, zorder=2)
            ax.plot_wireframe(xi, eta, values, rstride=4, cstride=4, **GRID)

        # Dashed footprint at z=0 and a point on the unique unit-valued node.
        perimeter = TRIANGLE if is_triangle else CORNERS
        x, y = np.array((*perimeter, perimeter[0])).T
        ax.plot(x, y, np.zeros_like(x), color="#596675", linestyle="--", linewidth=.7, zorder=1)
        ax.plot([node[0]]*2, [node[1]]*2, [0, 1], linestyle=":", color="#526676", linewidth=.8, zorder=1)
        ax.scatter(*node, 1, color="#173144", edgecolors="white", linewidths=.8,
                   s=31, depthshade=False, clip_on=False, zorder=4)

        symbol = "Q" if family == "q1" else "N"
        ticks = (0, 1) if is_triangle else (-1, 0, 1)
        ax.set(xlim=(lower, 1), ylim=(lower, 1), zlim=(-.125, 1.04), xticks=ticks, yticks=ticks)
        ax.set_zticks((0, .5, 1), labels=("0", "½", "1"))
        ax.set_xlabel("ξ", labelpad=-3, fontsize=12)
        ax.set_ylabel("η", labelpad=-3, fontsize=12)
        ax.set_zlabel(f"${symbol}_{i}$", labelpad=-4, rotation=0)
        ax.zaxis.set_rotate_label(False)
        ax.tick_params(labelsize=9, pad=0)
        for coord in (ax.xaxis, ax.yaxis, ax.zaxis):
            coord.pane.set_visible(False)
            coord.line.set_color("#697780")
        ax.grid(False)
        fig.subplots_adjust(left=.015, right=.96, bottom=.14, top=.945)
        fig.savefig(DEST / f"{family}-{i}.webp", dpi=235, pil_kwargs={"lossless": True})
        plt.close(fig)


if __name__ == "__main__":
    DEST.mkdir(exist_ok=True)
    for name in ("p1", "quad5", "q1"):
        plot_family(name)

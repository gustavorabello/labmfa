"""Amostragem para gráficos dos campos Q1 e Q1 + bolha na geometria física."""
import numpy as np
from matplotlib.collections import LineCollection
from matplotlib.colors import Normalize
from matplotlib.ticker import FixedLocator, MaxNLocator
from matplotlib.tri import Triangulation
from matplotlib import patheffects


class Quad5View:
    def __init__(self, x, y, ien, pixels=650):
        self.ien = ien
        self.corners = ien[:, :4]
        self.extent = (x.min(), x.max(), y.min(), y.max())
        self.pixels = pixels
        self.triangles = self.corners[:, [0, 1, 2, 0, 2, 3]].reshape(-1, 3)
        edges = np.stack((self.corners, np.roll(self.corners, -1, axis=1)), axis=-1)
        self.edges = np.unique(np.sort(edges.reshape(-1, 2), axis=1), axis=0)
        self.update_geometry(x, y)

    def update_geometry(self, x, y):
        points = np.column_stack((x, y))
        self.segments = points[self.edges]
        # Os triângulos só localizam o quadrilátero. A interpolação usa o seu mapa Q1.
        self.finder = Triangulation(x, y, self.triangles).get_trifinder()
        p0, p1, p2, p3 = points[self.corners].transpose(1, 0, 2)
        self.map_coeffs = (p0, p1-p0, p3-p0, p0-p1+p2-p3)
        self.shape, self.raster = self.grid_locations(self.extent, self.pixels)

    def grid_locations(self, extent, pixels):
        xmin, xmax, ymin, ymax = extent
        size = np.array([xmax-xmin, ymax-ymin])
        columns, rows = np.maximum(2, np.rint(pixels*size/size.max()).astype(int))
        px = xmin + (np.arange(columns)+0.5)*size[0]/columns
        py = ymin + (np.arange(rows)+0.5)*size[1]/rows
        xx, yy = np.meshgrid(px, py)
        return (rows, columns), self.locate(xx.ravel(), yy.ravel())

    def locate(self, x, y):
        elem = self.finder(x, y) // 2
        inside = elem >= 0
        elem = elem[inside]
        p0, a, b, c = (v[elem] for v in self.map_coeffs)
        dx, dy = x[inside] - p0[:, 0], y[inside] - p0[:, 1]
        r = np.full(len(elem), 0.5)
        s = r.copy()
        for _ in range(12):
            ar, br = a[:, 0] + c[:, 0]*s, a[:, 1] + c[:, 1]*s
            as_, bs = b[:, 0] + c[:, 0]*r, b[:, 1] + c[:, 1]*r
            rx = dx - a[:, 0]*r - as_*s
            ry = dy - a[:, 1]*r - bs*s
            det = ar*bs - as_*br
            dr, ds = (bs*rx-as_*ry)/det, (ar*ry-br*rx)/det
            r += dr
            s += ds
            if max(np.max(abs(dr), initial=0), np.max(abs(ds), initial=0)) < 1e-11:
                break
        else:
            raise ValueError("Quad5: a inversão do mapa para o gráfico não convergiu.")
        weights = np.stack(((1-r)*(1-s), r*(1-s), r*s, (1-r)*s), axis=1)
        return inside, elem, weights, 16*r*(1-r)*s*(1-s)

    def sample(self, values, *, velocity=False, locations=None):
        inside, elem, weights, bubble = self.raster if locations is None else locations
        corners = values[self.corners]
        field = np.einsum("ij,ij->i", weights, corners[elem])
        if velocity:
            correction = values[self.ien[:, 4]] - corners.mean(axis=1)
            field += bubble * correction[elem]
        result = np.full(inside.size, np.nan)
        result[inside] = field
        return result.reshape(self.shape) if locations is None else result

    def draw_mesh(self, ax):
        mesh = LineCollection(self.segments, colors="#25364a", linewidths=0.32, alpha=0.55, zorder=2)
        mesh.set_path_effects([patheffects.Stroke(linewidth=0.6, foreground="white"),
                               patheffects.Normal()])
        ax.add_collection(mesh)
        return mesh


class FieldPanel:
    """Uma imagem amostrada no espaço físico com escala própria a cada quadro."""
    def __init__(self, ax, extent, title, cmap, limits=None):
        ax.set(xlabel="x", ylabel="y", title=title, aspect="equal")
        self.image = ax.imshow(np.zeros((2, 2)), extent=extent, origin="lower",
                               interpolation="nearest", cmap=cmap, aspect="equal")
        self.fixed = limits is not None
        self.image.set_clim(*(limits if self.fixed else (0, 1)))
        self.bar = ax.figure.colorbar(self.image, ax=ax, fraction=0.044, pad=0.035)

    def update(self, field):
        self.image.set_data(field)
        if not self.fixed:
            lo, hi = np.nanmin(field), np.nanmax(field)
            if lo == hi:
                pad = max(abs(lo)*0.01, 1e-10)
                self.image.set_norm(Normalize(lo-pad, hi+pad))
                self.bar.locator = FixedLocator([lo])
            else:
                self.image.set_norm(Normalize(lo, hi))
                self.bar.locator = MaxNLocator(nbins=5)
            self.bar.update_ticks()

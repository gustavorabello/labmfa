"""Fluid-on-object force as the negative exterior weak momentum residual.

F_i = integral[p grad(w)_i - tau_ij grad(w)_j - rho a_i w + b_i w] dOmega.
The scalar lifting w is one on the object and zero on the outer boundary.
Terms depend on the lifting; only their sum represents the resultant force.
All quantities are dimensionless, per unit depth. No surface-stress integration.
"""
import numpy as np
from scipy.spatial import cKDTree


class WeakQuadrature:
    """Q1 geometry/pressure, QUAD5 velocity and physical Gauss weights."""
    def __init__(self, x, y, ien, elem, xi, eta, weights):
        self.elem = np.asarray(elem)
        self.nodes = ien[self.elem]
        xi, eta = np.asarray(xi)[:, None], np.asarray(eta)[:, None]
        sx, sy = np.array([-1, 1, 1, -1]), np.array([-1, -1, 1, 1])
        self.p = (1+sx*xi)*(1+sy*eta)/4
        px, py = sx*(1+sy*eta)/4, sy*(1+sx*xi)/4
        bubble = (1-xi**2)*(1-eta**2)
        bx, by = -2*xi*(1-eta**2), -2*eta*(1-xi**2)
        self.v = np.column_stack((self.p-bubble/4, bubble))
        nx, ny = np.column_stack((px-bx/4, bx)), np.column_stack((py-by/4, by))
        xe, ye = x[self.nodes[:, :4]], y[self.nodes[:, :4]]
        xx, xy = np.sum(xe*px, axis=1), np.sum(xe*py, axis=1)
        yx, yy = np.sum(ye*px, axis=1), np.sum(ye*py, axis=1)
        det = xx*yy-xy*yx
        if np.any(det <= 0):
            raise ValueError("Force quadrature encountered an inverted element.")
        self.dx = (yy[:, None]*nx-yx[:, None]*ny)/det[:, None]
        self.dy = (xx[:, None]*ny-xy[:, None]*nx)/det[:, None]
        self.pdx = (yy[:, None]*px-yx[:, None]*py)/det[:, None]
        self.pdy = (xx[:, None]*py-xy[:, None]*px)/det[:, None]
        self.weights = np.asarray(weights)*det
        self.points = np.column_stack((np.sum(xe*self.p, axis=1), np.sum(ye*self.p, axis=1)))

    def velocity(self, values):
        return np.einsum("qi,qij->qj", self.v, values[self.nodes])

    def functional(self, pressure, velocity, acceleration, mu, rho, body, lift, grad_lift,
                   *, symmetric=True):
        """body is force per volume at Gauss points; acceleration is material."""
        p = np.sum(self.p*pressure[self.nodes[:, :4]], axis=1)
        gradient = np.stack((np.einsum("qi,qij->qj", self.dx, velocity[self.nodes]),
                             np.einsum("qi,qij->qj", self.dy, velocity[self.nodes])), axis=2)
        stress = gradient + gradient.transpose(0, 2, 1) if symmetric else gradient
        stress = np.broadcast_to(mu, (len(p),))[:, None, None]*stress
        weighted_lift = self.weights*lift
        fp = np.sum((self.weights*p)[:, None]*grad_lift, axis=0)
        fv = -np.einsum("q,qij,qj->i", self.weights, stress, grad_lift)
        fi = -np.sum((weighted_lift*rho)[:, None]*self.velocity(acceleration), axis=0)
        fb = np.sum(weighted_lift[:, None]*body, axis=0)
        return dict(pressure=fp, viscous=fv, inertia=fi, body=fb, total=fp+fv+fi+fb)


def element_rule(elements, subdivisions=1):
    """Tensor Gauss 3 x 3, optionally on uniform reference subcells."""
    g, w = np.polynomial.legendre.leggauss(3)
    centers = -1+(2*np.arange(subdivisions)+1)/subdivisions
    g = (centers[:, None]+g/subdivisions).ravel()
    w = np.tile(w/subdivisions, subdivisions)
    xi, eta = np.meshgrid(g, g)
    weights = np.outer(w, w).ravel()
    return (np.repeat(elements, len(weights)), np.tile(xi.ravel(), len(elements)),
            np.tile(eta.ravel(), len(elements)), np.tile(weights, len(elements)))


class ObstacleFunctional:
    """Q1 lifting on every fluid element sharing a node with the solid."""
    def __init__(self, x, y, ien, boundary_faces):
        faces = np.asarray(boundary_faces)
        local = faces % 4
        solid = np.unique(np.r_[ien[faces//4, local], ien[faces//4, (local+1) % 4]])
        values = np.zeros(len(x))
        values[solid] = 1
        elements = np.flatnonzero(np.any(values[ien[:, :4]], axis=1))
        self.quad = WeakQuadrature(x, y, ien, *element_rule(elements))
        nodal = values[self.quad.nodes[:, :4]]
        self.lift = np.sum(self.quad.p*nodal, axis=1)
        self.grad_lift = np.column_stack((np.sum(self.quad.pdx*nodal, axis=1),
                                          np.sum(self.quad.pdy*nodal, axis=1)))

    def evaluate(self, pressure, velocity, acceleration, viscosity):
        # Same Laplacian weak operator as the NS solver. At an incompressible
        # no-slip wall its continuum traction equals the Newtonian traction.
        return self.quad.functional(pressure, velocity, acceleration, viscosity, 1.,
                                    np.zeros((len(self.lift), 2)), self.lift, self.grad_lift,
                                    symmetric=False)


def polygon_distance(points, front):
    """Signed distance (positive outside) and gradient for a clockwise polygon.

    A midpoint KD-tree prunes segments. The segment half-length bound checks
    that unqueried segments cannot be closer; queries expand where necessary.
    """
    edge = np.roll(front, -1, axis=0)-front
    mid = front+edge/2
    length2 = np.sum(edge*edge, axis=1)
    tree = cKDTree(mid)
    k = min(4, len(front))
    active = np.arange(len(points))
    distance = np.empty(len(points))
    gradient = np.empty_like(points)
    while len(active):
        center_dist, ids = tree.query(points[active], k=k)
        delta = points[active, None]-front[ids]
        parameter = np.clip(np.sum(delta*edge[ids], axis=2)/length2[ids], 0, 1)
        offset = delta-parameter[:, :, None]*edge[ids]
        dist2 = np.sum(offset*offset, axis=2)
        best = np.argmin(dist2, axis=1)
        row = np.arange(len(active))
        d = np.sqrt(dist2[row, best])
        exact = (center_dist[:, -1]-np.sqrt(length2.max())/2 >= d) | (k == len(front))
        chosen = ids[row, best]
        normal = np.column_stack((-edge[chosen, 1], edge[chosen, 0]))
        closest = offset[row, best]
        sign = np.where(np.sum(closest*normal, axis=1) >= 0, 1., -1.)
        target = active[exact]
        distance[target] = (sign*d)[exact]
        grad = np.divide(closest, d[:, None], out=normal/np.sqrt(length2[chosen, None]),
                         where=d[:, None] > 1e-14)*sign[:, None]
        gradient[target] = grad[exact]
        active = active[~exact]
        k = min(2*k, len(front))
    return distance, gradient


def interface_functional(x, y, ien, front, pressure, velocity, acceleration,
                         mu_element, rho_element, gravity, capillary_density,
                         Re, band, *, subdivisions=6):
    """Exterior weak functional for the regularized two-phase equations.

    Integrate the outer band 0 < distance < band. Cut cells use subcell Gauss;
    no sample inside the object contributes. The lifting is 1 on the front,
    0 outside the band and 0 on the domain boundary, including narrow films.
    """
    corners = np.stack((x[ien[:, :4]], y[ien[:, :4]]), axis=2)
    center = corners.mean(axis=1)
    radius = np.linalg.norm(corners-center[:, None], axis=2).max(axis=1)
    distance, _ = polygon_distance(center, front)
    elements = np.flatnonzero((distance+radius > 0) & (distance-radius < band))
    rule = element_rule(elements, subdivisions)
    quad = WeakQuadrature(x, y, ien, *rule)
    d, grad = polygon_distance(quad.points, front)
    # Only exterior points in the compact support contribute.
    keep = (d > 0) & (d < band)
    # Slice the rule before rebuilding to retain a small working quadrature.
    quad = WeakQuadrature(x, y, ien, *(v[keep] for v in rule))
    d, grad = d[keep], grad[keep]
    px, py = quad.points.T
    sides = np.column_stack((px-x.min(), x.max()-px, py-y.min(), y.max()-py))
    side = np.argmin(sides, axis=1)
    wall = sides[np.arange(len(side)), side]
    grad_wall = np.array([[1., 0.], [-1., 0.], [0., 1.], [0., -1.]])[side]
    taper = wall/(wall+d)
    grad_taper = (d[:, None]*grad_wall-wall[:, None]*grad)/(wall+d)[:, None]**2
    lift = (1-d/band)*taper
    grad_lift = (1-d/band)[:, None]*grad_taper-taper[:, None]*grad/band
    rho, mu = rho_element[quad.elem], mu_element[quad.elem]/Re
    # L2 element projection of the actual assembled capillary load, so the
    # Gauss integral reproduces that load for every QUAD5 test function.
    capillary = np.einsum("qi,qij->qj", quad.v, capillary_density[quad.elem])
    body = rho[:, None]*gravity + capillary
    # A constant pressure has zero resultant on a closed interface. Removing
    # the band mean prevents subcell quadrature error from amplifying a gauge
    # offset, while leaving the continuum functional unchanged.
    pq = np.sum(quad.p*pressure[quad.nodes[:, :4]], axis=1)
    reference = np.average(pq, weights=quad.weights)
    return quad.functional(pressure-reference, velocity, acceleration, mu, rho, body, lift, grad_lift)


class ForceHistoryPlot:
    """Histories of the resultant and the four terms of the weak functional."""
    def __init__(self, axes, tr, duration):
        self.axes, self.times = axes, []
        self.values = {key: [] for key in ("total", "pressure", "viscous", "inertia", "body")}
        self.lines = {}
        for component, ax in enumerate(axes):
            for key, color, style in (("total", "#174d79", "-"),
                                      ("pressure", "#c15d00", "--"),
                                      ("viscous", "#23836d", ":"),
                                      ("inertia", "#a84b94", "-."),
                                      ("body", "#67717c", "--")):
                self.lines[component, key], = ax.plot([], [], style, color=color,
                                                     linewidth=1.6, label=tr("force."+key))
            ax.set(title=tr("force.x" if component == 0 else "force.y"),
                   xlabel="t", ylabel=r"$F_x^*$" if component == 0 else r"$F_y^*$",
                   xlim=(0, duration))
            ax.ticklabel_format(axis="y", useOffset=False)
            ax.grid(alpha=.2)
            ax.legend(fontsize=7, loc="best", ncol=2)

    def record(self, time, forces):
        if forces is None:
            return  # Initial material acceleration has not been solved yet.
        self.times.append(time)
        for key in self.values:
            self.values[key].append(forces[key].copy())

    def update(self):
        for key, values in self.values.items():
            if values:
                for component in range(2):
                    self.lines[component, key].set_data(self.times, np.asarray(values)[:, component])
        for ax in self.axes:
            ax.relim()
            ax.autoscale_view(scalex=False)

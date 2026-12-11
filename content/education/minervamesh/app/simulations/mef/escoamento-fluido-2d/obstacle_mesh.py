"""Graded, body-fitted meshes for a rectangular channel with one solid obstacle."""

from itertools import pairwise

import numpy as np
from airfoil import KarmanTrefftz
from matplotlib.path import Path
from matplotlib.tri import Triangulation
from scipy.spatial import cKDTree


def coordinates(z):
    return np.column_stack((z.real, z.imag))


def contour_arcs(shape, p, L, H):
    center = complex(p.get("cx", L / 2), p.get("cy", H / 2))
    if shape == "karman-trefftz":
        profile = KarmanTrefftz(p)
        angles = [0, profile.nose_angle, 2 * np.pi]
        return [profile.physical(np.exp(1j * np.linspace(a, b, 1025))) for a, b in pairwise(angles)]
    if shape == "cylinder":
        a = b = p.get("r", 0.2 * H)
    else:
        a = p.get("w", (0.48 if shape == "ellipse" else 0.36) * H) / 2
        b = a if shape == "square" else p.get("h", 0.30 * H) / 2
    if not (np.isfinite([a, b]).all() and min(a, b) > 0):
        raise ValueError("As dimensões do obstáculo devem ser positivas.")
    if shape in ("cylinder", "ellipse"):
        arcs = []
        for i in range(4):
            t = np.linspace(i * np.pi / 2, (i + 1) * np.pi / 2, 257)
            arcs.append(center + a * np.cos(t) + 1j * b * np.sin(t))
        return arcs
    if shape in ("rectangle", "square"):
        vertices = [-a - 1j * b, a - 1j * b, a + 1j * b, -a + 1j * b]
    elif shape == "triangle":
        vertices = [-a - 1j * b, a - 1j * b, 1j * b]
    else:
        raise ValueError(f"Geometria desconhecida ({shape}).")
    vertices = center + np.asarray(vertices)
    return [np.array([v, w]) for v, w in zip(vertices, np.roll(vertices, -1))]


def fluid_triangulation(shape, params, nx, ny, *, split_quads=False, refinement=1.0):
    """Fill the fluid by local spacing and recover every internal boundary edge."""
    L, H = params.get("L", 4.0), params.get("H", 1.0)
    if min(nx, ny) < 9:
        raise ValueError("O canal com obstrução exige pelo menos 9 nós por eixo.")
    arcs = contour_arcs(shape, params, L, H)
    outline = np.concatenate([arc[:-1] for arc in arcs] + [arcs[-1][-1:]])
    if not ((outline.real > 0) & (outline.real < L) & (outline.imag > 0) & (outline.imag < H)).all():
        raise ValueError("A obstrução precisa caber inteiramente dentro do canal.")
    lengths = np.r_[0.0, np.cumsum(abs(np.diff(outline)))]
    perimeter = lengths[-1]
    # A parent cell will be subdivided for Quad5. Use a coarser seed grid there.
    far = (2.2 if split_quads else 1.15) * np.sqrt(L * H / ((nx - 1) * (ny - 1)))
    near = min(0.55 * far, perimeter / 34)
    # Scale the complete size field, including the near-wall cap, together.
    far, near = far/refinement, near/refinement
    growth = 0.27/refinement
    corners = np.r_[0, np.cumsum([len(arc) - 1 for arc in arcs])]
    wall_s = np.concatenate(
        [
            np.linspace(a, b, max(2, int(np.ceil((b - a) / near))), endpoint=False)
            for a, b in zip(lengths[corners[:-1]], lengths[corners[1:]])
        ]
    )

    def at(s):
        return np.interp(s, lengths, outline)

    wall_path = Path(coordinates(outline))
    wall_samples = at(np.linspace(0, perimeter, int(np.ceil(5 * perimeter / near)), endpoint=False))
    wall_tree = cKDTree(coordinates(wall_samples))

    def spacing(points):
        dist = wall_tree.query(points)[0]
        return np.minimum(far, near + growth * dist)

    # Redistribute all four exterior sides by the same size field as the bulk.
    box = np.array([0j, complex(L, 0), complex(L, H), complex(0, H)])
    sides = []
    for a, b in zip(box, np.roll(box, -1)):
        probe = np.linspace(a, b, max(65, int(8 * abs(b - a) / far)))
        weights = 1 / spacing(coordinates(probe))
        metric = np.r_[0.0, np.cumsum(0.5 * (weights[:-1] + weights[1:]) * abs(probe[1] - probe[0]))]
        sides.append(
            np.interp(np.linspace(0, metric[-1], max(2, round(metric[-1])), endpoint=False), metric, probe)
        )
    outer = coordinates(np.concatenate(sides))
    fixed = np.vstack((outer, coordinates(at(wall_s))))

    # Saturate overlapping size bands with reproducible variable-distance points.
    # The fine candidate lattice covers only a neighborhood of the contour.
    rng = np.random.default_rng(2026)
    bulk = np.empty((0, 2))
    nlevels = int(np.ceil(np.log(far / near) / np.log(1.45))) + 1
    levels = np.geomspace(near, far, nlevels)
    for i, h in enumerate(levels):
        reach = (1.4 * h - near) / growth
        x0, x1 = max(0.0, outline.real.min() - reach), min(L, outline.real.max() + reach)
        y0, y1 = max(0.0, outline.imag.min() - reach), min(H, outline.imag.max() + reach)
        if i == nlevels - 1:
            x0, x1, y0, y1 = 0.0, L, 0.0, H
        pitch = 0.43 * h
        u, v = np.meshgrid(np.arange(x0, x1, pitch), np.arange(y0, y1, pitch))
        candidates = np.column_stack((u.ravel(), v.ravel()))
        candidates += pitch * rng.uniform(0.1, 0.9, size=candidates.shape)
        sites = candidates[(candidates[:, 0] < L) & (candidates[:, 1] < H)]
        sizes = spacing(sites)
        keep = (sizes <= h * 1.22) & (sizes >= h / 1.45) & ~wall_path.contains_points(sites)
        keep &= cKDTree(np.vstack((fixed, bulk))).query(sites)[0] >= 0.8 * sizes
        sites, sizes = sites[keep], sizes[keep]
        if not len(sites):
            continue
        neighbors = cKDTree(sites).query_ball_point(sites, 0.84 * sizes)
        available = np.ones(len(sites), dtype=bool)
        chosen = []
        for idx in rng.permutation(len(sites)):
            if available[idx]:
                chosen.append(idx)
                available[neighbors[idx]] = False
        bulk = np.vstack((bulk, sites[chosen]))

    # The surface samples include all geometric corners and both airfoil tips.
    # Recover a missing constrained edge by bisecting its arc-length interval.
    for _ in range(12):
        wall = coordinates(at(wall_s))
        points = np.vstack((outer, bulk, wall))
        mesh = Triangulation(*points.T)
        edges = {tuple(edge) for edge in np.sort(mesh.edges, axis=1)}
        wall_ids = np.arange(len(points) - len(wall), len(points))
        missing = [tuple(sorted((i, j))) not in edges for i, j in zip(wall_ids, np.roll(wall_ids, -1))]
        mid_s = (wall_s + np.r_[wall_s[1:], perimeter]) / 2
        if not any(missing):
            break
        wall_s = np.sort(np.r_[wall_s, mid_s[missing]])
    else:
        raise ValueError("Não foi possível resolver o contorno do obstáculo nesta malha.")
    solid = Path(wall).contains_points(points[mesh.triangles].mean(axis=1))
    triangles = mesh.triangles[~solid]
    # Relax fluid vertices only. Positive signed areas protect the fitted wall.
    fixed_nodes = np.r_[np.arange(len(outer)), wall_ids]
    points = relax(points, triangles, fixed_nodes, iterations=4)
    return points, triangles, wall_ids, coordinates(at(mid_s))


def relax(points, cells, fixed, iterations):
    """Laplacian smoothing with fixed boundaries and a convexity-preserving step."""
    edges = np.stack((cells, np.roll(cells, -1, axis=1)), axis=-1).reshape(-1, 2)
    a, b = np.unique(np.sort(edges, axis=1), axis=0).T
    src, dst = np.r_[a, b], np.r_[b, a]
    degree = np.bincount(src, minlength=len(points))
    for _ in range(iterations):
        avg = np.column_stack(
            [np.bincount(src, weights=values[dst], minlength=len(points)) / degree for values in points.T]
        )
        update = 0.55 * (avg - points)
        update[fixed] = 0
        for _ in range(9):
            trial = points + update
            xy = trial[cells]
            v = np.roll(xy, -1, axis=1) - xy
            w = np.roll(v, -1, axis=1)
            bad = np.any(v[:, :, 0] * w[:, :, 1] <= v[:, :, 1] * w[:, :, 0], axis=1)
            if not bad.any():
                points = trial
                break
            update[np.unique(cells[bad])] *= 0.5
    return points


def obstacle_tri_mesh(shape, params, nx, ny):
    points, triangles, wall, _ = fluid_triangulation(shape, params, nx, ny)
    return points[:, 0], points[:, 1], Triangulation(*points.T, triangles), len(wall)


def obstacle_quad_mesh(shape, params, nx, ny, *, refinement=1.0):
    """Recombine neighboring fluid triangles and make a conforming all-quad mesh."""
    pts, tri, wall, arc_mids = fluid_triangulation(shape, params, nx, ny, split_quads=True,
                                                refinement=refinement)
    edges = np.stack((tri, np.roll(tri, -1, axis=1)), axis=-1).reshape(-1, 2)
    ordered = np.sort(edges, axis=1)
    order = np.lexsort((ordered[:, 1], ordered[:, 0]))
    both = np.all(ordered[order[:-1]] == ordered[order[1:]], axis=1)
    left, right = order[:-1][both], order[1:][both]
    t1, t2 = left // 3, right // 3
    merged = np.column_stack(
        (edges[left, 0], tri[t2, (right % 3 + 2) % 3], edges[left, 1], tri[t1, (left % 3 + 2) % 3])
    )
    v = np.roll(pts[merged], -1, axis=1) - pts[merged]
    w = np.roll(v, -1, axis=1)
    # Scaled corner Jacobian and edge ratio favor square, convex pairs.
    side = np.linalg.norm(v, axis=2)
    sine = (v[:, :, 0] * w[:, :, 1] - v[:, :, 1] * w[:, :, 0]) / (side * np.roll(side, -1, axis=1))
    score = sine.min(axis=1) * side.min(axis=1) / side.max(axis=1)
    available = np.ones(len(tri), dtype=bool)
    pairs = []
    for i in np.argsort(-score):
        if score[i] < 0.40:
            break
        if available[t1[i]] and available[t2[i]]:
            pairs.append(i)
            available[[t1[i], t2[i]]] = False

    # Shared edge midpoints give three quads per residual triangle and four
    # per merged pair. This also gives the bipartite Q1 pressure coloring.
    parents = (tri[available], merged[pairs])
    faces = np.vstack([np.stack((p, np.roll(p, -1, axis=1)), axis=-1).reshape(-1, 2) for p in parents])
    unique, inv, owners = np.unique(np.sort(faces, axis=1), axis=0, return_inverse=True, return_counts=True)
    mid = pts[unique].mean(axis=1)
    wall_lookup = {tuple(sorted((a, b))): xy for a, b, xy in zip(wall, np.roll(wall, -1), arc_mids)}
    for i in np.flatnonzero(owners == 1):
        key = tuple(unique[i])
        if key in wall_lookup:
            mid[i] = wall_lookup[key]
    centers = np.vstack([pts[p].mean(axis=1) for p in parents])
    vertices = np.vstack((pts, mid, centers))
    mid_ids = len(pts) + inv.ravel()
    quads = []
    start, center = 0, len(pts) + len(mid)
    for poly in parents:
        count, corners = poly.shape
        face = mid_ids[start : start + poly.size].reshape(poly.shape)
        ids = np.broadcast_to(np.arange(center, center + count)[:, None], poly.shape)
        quads.append(np.stack((poly, face, ids, np.roll(face, 1, axis=1)), axis=-1).reshape(-1, 4))
        center += count
        start += count * corners
    quads = np.vstack(quads)
    boundary = np.flatnonzero(owners == 1)
    fixed = np.r_[np.unique(unique[boundary]), len(pts) + boundary]
    vertices = relax(vertices, quads, fixed, iterations=5)
    checker = np.r_[np.ones(len(pts)), -np.ones(len(mid)), np.ones(len(centers))]
    return vertices[:, 0], vertices[:, 1], quads, checker

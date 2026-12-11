#!/usr/bin/env python3
"""Analytical checks of weak force functionals and mesh-refinement wiring.

Run in the same NumPy/SciPy/Matplotlib environment as validate_minervamesh_flows.py.
Short runs and manufactured fields do not establish long-time convergence.
"""
import asyncio
import unittest
import numpy as np
from validate_minervamesh_flows import NS, TP
from flow_forces import WeakQuadrature, ObstacleFunctional, element_rule, interface_functional
from obstacle_mesh import obstacle_quad_mesh


def obstacle(shape="cylinder", refinement=1.):
    params = dict(L=4., H=1., cx=2., cy=.5, chord=.7, thickness=.12,
                  camber=.04, incidence=6., trailing_angle=12.)
    x, y, quad, _ = obstacle_quad_mesh(shape, params, 25, 13, refinement=refinement)
    nv = len(x)
    ien = np.column_stack((quad, np.arange(nv, nv+len(quad))))
    x, y = np.r_[x, x[quad].mean(axis=1)], np.r_[y, y[quad].mean(axis=1)]
    edges = np.column_stack((quad.ravel(), np.roll(quad, -1, axis=1).ravel()))
    _, inverse, counts = np.unique(np.sort(edges, axis=1), axis=0, return_inverse=True, return_counts=True)
    faces = np.flatnonzero(counts[inverse] == 1)
    edge = edges[faces]
    outer = ((x[edge] == 0).all(axis=1) | (x[edge] == 4).all(axis=1)
             | (y[edge] == 0).all(axis=1) | (y[edge] == 1).all(axis=1))
    faces, edge = faces[~outer], edge[~outer]
    a, b = edge.T
    area = -.5*np.sum(x[a]*y[b]-x[b]*y[a])
    return x, y, ien, faces, area


class WeakForces(unittest.TestCase):
    def test_closed_obstacle_pressure_and_inertia_balance(self):
        for shape in ("cylinder", "ellipse", "square", "rectangle", "triangle", "karman-trefftz"):
            with self.subTest(shape=shape):
                x, y, ien, faces, area = obstacle(shape)
                functional = ObstacleFunctional(x, y, ien, faces)
                velocity = np.zeros((len(x), 2))
                acceleration = np.tile([-1., -2.], (len(x), 1))
                force = functional.evaluate(x+2*y, velocity, acceleration, .01)
                np.testing.assert_allclose(force["total"], -area*np.array([1., 2.]), atol=2e-13)
                shifted = functional.evaluate(x+2*y+137., velocity, acceleration, .01)
                np.testing.assert_allclose(force["total"], shifted["total"], atol=2e-12)

    def test_shear_sign_and_bubble_gradient(self):
        x, y = np.array([0., 1, 1, 0, .5]), np.array([0., 0, 1, 1, .5])
        ien = np.arange(5)[None]
        q = WeakQuadrature(x, y, ien, *element_rule(np.array([0])))
        zero = np.zeros((5, 2)); body = np.zeros((9, 2)); p = np.zeros(4)
        mu = .3
        result = q.functional(p, np.column_stack((y, np.zeros(5))), zero, mu, 1., body,
                              1-q.points[:, 1], np.tile([0., -1.], (9, 1)))
        np.testing.assert_allclose(result["viscous"], [mu, 0.], atol=1e-14)
        velocity = zero.copy(); velocity[4, 0] = 1.
        result = q.functional(p, velocity, zero, mu, 1., body, q.v[:, 4],
                              np.column_stack((q.dx[:, 4], q.dy[:, 4])), symmetric=False)
        np.testing.assert_allclose(result["viscous"], [-mu*256/45, 0.], atol=1e-14)

    def test_interface_hydrostatic_force_and_pressure_gauge(self):
        f = next(TP.simulate_planar("staticDroplet", nx=25))
        x, y, ien = f["X"], f["Y"], f["IEN"]
        zero = np.zeros((len(x), 2)); ones = np.ones(len(ien))
        def evaluate(offset, subdivisions=6):
            return interface_functional(x, y, ien, f["front"], 2*y+offset, zero, zero,
                                        ones, ones, np.array([0., 2.]), np.zeros((len(ien), 5, 2)),
                                        1., 2*f["hm"], subdivisions=subdivisions)
        force = evaluate(0.)
        np.testing.assert_allclose(force["total"], [0., -2*f["area"]], atol=.012)
        np.testing.assert_allclose(force["total"], evaluate(1000.)["total"], atol=2e-12)
        fine = evaluate(0., 12)
        self.assertLess(np.linalg.norm(fine["total"]-[0., -2*f["area"]]), .003)

    def test_histories_include_unsaved_steps_and_all_terms(self):
        for shape in ("cylinder", "karman-trefftz"):
            f = asyncio.run(NS.solve_navier_stokes(dict(scenario="obstruction", geo_type=shape,
                    nx=25, ny=13, total_steps=4, steps_per_frame=3)))
            history = f["force_history"]
            np.testing.assert_allclose(history["time"], np.arange(1, 5)*.05)
            self.assertTrue(np.isfinite(history["total"]).all())
            np.testing.assert_allclose(history["total"], sum(history[k] for k in
                                      ("pressure", "viscous", "inertia", "body")), atol=1e-14)
            self.assertGreater(history["total"][-1, 0], 0.)
        for case in TP.CASES:
            for f in TP.simulate_planar(case, total_steps=2):
                forces = f["forces"]
                if f["step"] == 0:
                    self.assertIsNone(forces)
                    continue
                self.assertTrue(np.isfinite(forces["total"]).all())
                np.testing.assert_allclose(forces["total"], sum(forces[k] for k in
                                          ("pressure", "viscous", "inertia", "body")), atol=1e-14)
        f = asyncio.run(NS.solve_navier_stokes(dict(scenario="cavity", nx=9, ny=9, total_steps=1)))
        self.assertEqual(len(f["force_history"]["time"]), 0)

    def test_global_refinement_preserves_geometry(self):
        for shape in ("cylinder", "karman-trefftz"):
            coarse, fine = obstacle(shape), obstacle(shape, 2.)
            self.assertGreater(len(fine[2]), 2.5*len(coarse[2]))
            self.assertGreater(len(fine[3]), 1.5*len(coarse[3]))
            self.assertAlmostEqual(fine[4], coarse[4], delta=.001)
            for mesh in (coarse, fine):
                np.testing.assert_allclose([mesh[0].min(), mesh[0].max(), mesh[1].min(), mesh[1].max()], [0, 4, 0, 1])
        params = dict(scenario="cavity", nx=9, ny=9, total_steps=1)
        coarse = asyncio.run(NS.solve_navier_stokes(params))
        fine = asyncio.run(NS.solve_navier_stokes(dict(params, refinement=2.)))
        self.assertEqual(len(fine["IEN"]), 4*len(coarse["IEN"]))
        for factor in (0, .25, 4, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                asyncio.run(NS.solve_navier_stokes(dict(params, refinement=factor)))


if __name__ == "__main__":
    unittest.main(verbosity=2)

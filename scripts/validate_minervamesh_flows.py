#!/usr/bin/env python3
"""Short numerical checks for the physical controls in MinervaMesh.

Run with a Python environment containing NumPy, SciPy and Matplotlib:
    MPLCONFIGDIR=/tmp/minervamesh-mpl python scripts/validate_minervamesh_flows.py
These checks cover control wiring and short steps, not long-time convergence.
"""
import asyncio
import importlib.util
from pathlib import Path
import unittest

import numpy as np


BASE = Path(__file__).resolve().parents[1] / "content/education/minervamesh/app/simulations/mef/escoamento-fluido-2d"


def load(name):
    spec = importlib.util.spec_from_file_location(name, BASE/name/"simulation.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


TP = load("escoamento-bifasico")
NS = load("navier-stokes-quad5")


def finish(case, **params):
    for frame in TP.simulate_planar(case, total_steps=2, **params):
        pass
    return frame


class PhysicalControls(unittest.TestCase):
    def test_global_refinement_keeps_geometry_and_element_scheme(self):
        for case, cfg in TP.CASES.items():
            base = next(TP.simulate_planar(case))
            for factor in (.5, 1., 1.5, 2.):
                with self.subTest(case=case, refinement=factor):
                    f = next(TP.simulate_planar(case, refinement=factor))
                    self.assertEqual(f["nx"]-1, round((base["nx"]-1)*factor))
                    self.assertEqual(f["ny"]-1, round((base["ny"]-1)*factor))
                    self.assertEqual(f["IEN"].shape, (f["numElems"], 5))
                    self.assertEqual(f["numNodes"], f["numVerts"]+f["numElems"])
                    self.assertEqual(f["width"], base["width"])
                    self.assertEqual(f["height"], base["height"])
                    self.assertEqual(f["dt"], base["dt"])
                    self.assertEqual(f["total_steps"], base["total_steps"])
                    multiple = 20 if case == "risingBubbleTaylor" else 4
                    self.assertEqual(len(f["front"]) % multiple, 0)
                    self.assertLess(abs(len(f["front"])-factor*cfg["markers"]), multiple)
                    np.testing.assert_allclose(f["front"].min(axis=0), base["front"].min(axis=0), atol=.001)
                    np.testing.assert_allclose(f["front"].max(axis=0), base["front"].max(axis=0), atol=.001)
                    if factor == 1:
                        for field in ("X", "Y", "IEN", "front"):
                            np.testing.assert_array_equal(f[field], base[field])
            fine = finish(case, refinement=1.5)
            self.assertTrue(np.isfinite(fine["pressure"]).all())
            self.assertTrue(np.isfinite(fine["front"]).all())

    def test_invalid_refinement(self):
        for factor in (0, -.5, .25, 4, float("nan"), float("inf")):
            with self.subTest(refinement=factor), self.assertRaises(ValueError):
                next(TP.simulate_planar("staticDroplet", refinement=factor))

    def test_gravity_parameterization_preserves_solution(self):
        for case in ("risingBubble", "risingBubbleTaylor"):
            with self.subTest(case=case):
                direct = finish(case, N=225., Eo=12.)
                legacy = finish(case, Mo=12.**3/225.**2, Eo=12.)
                self.assertEqual(direct["props"]["Re"], 15.)
                for field in ("vx", "vy", "pressure", "front"):
                    np.testing.assert_allclose(direct[field], legacy[field], atol=1e-12)
                default = finish(case)
                self.assertFalse(np.allclose(direct["vx"], default["vx"]))

    def test_geometry_keeps_default_mesh_resolution(self):
        geometry = {
            "staticDroplet": dict(width=9., height=7., bRadius=.6),
            "oscillatingDroplet": dict(width=9., height=7., bRadius=.6, perturb=1.1),
            "risingBubble": dict(width=7., height=9., bRadius=.7, perturb=1.2),
            "risingBubbleTaylor": dict(width=14., height=1.4, body=3.5, rTail_a=.3, rTail_b=.55),
        }
        for case, params in geometry.items():
            with self.subTest(case=case):
                f = next(TP.simulate_planar(case, **params))
                self.assertEqual(f["numVerts"], TP.CASES[case]["nx"]*TP.CASES[case]["ny"])
                np.testing.assert_allclose([f["X"].max(), f["Y"].max()], [params["width"], params["height"]])
                self.assertTrue((f["front"] > 0).all())
                self.assertTrue((f["front"] < [params["width"], params["height"]]).all())
                if case != "risingBubbleTaylor":
                    radius, stretch = params["bRadius"], params.get("perturb", 1.)
                    np.testing.assert_allclose(f["diam"], [2*radius/stretch, 2*radius*stretch])
                end = finish(case, **params)
                self.assertTrue(np.isfinite(end["pressure"]).all())
                self.assertLess(abs(end["area"]/f["area"]-1), 1e-5)

    def test_phase_properties_change_the_solution(self):
        baseline = finish("risingBubble")
        for params in (dict(rho_in=.2), dict(mu_in=.2)):
            with self.subTest(params=params):
                f = finish("risingBubble", **params)
                self.assertTrue(np.isfinite(f["vx"]).all())
                self.assertFalse(np.allclose(f["vy"], baseline["vy"]))

    def test_invalid_geometry_and_gravity_parameters(self):
        for case, params in (
            ("risingBubble", dict(width=0)),
            ("risingBubble", dict(height=float("nan"))),
            ("risingBubble", dict(N=-1)),
            ("risingBubble", dict(width=.5, bRadius=.5)),
            ("risingBubbleTaylor", dict(height=.8, rTail_b=.45)),
        ):
            with self.subTest(case=case, params=params), self.assertRaises(ValueError):
                next(TP.simulate_planar(case, **params))

    def test_airfoil_mapping(self):
        from airfoil import KarmanTrefftz

        cfg = dict(L=4., H=1., cx=1.3, cy=.6, chord=.8, thickness=.13,
                   camber=.08, incidence=7., trailing_angle=18.)
        circle = np.exp(1j*np.linspace(0, 2*np.pi, 129))
        foil = KarmanTrefftz(cfg)
        tail, nose = foil.physical(np.array([1., np.exp(1j*foil.nose_angle)]))
        np.testing.assert_allclose((tail+nose)/2, cfg["cx"]+1j*cfg["cy"])
        np.testing.assert_allclose(tail-nose, cfg["chord"]*np.exp(-1j*np.deg2rad(cfg["incidence"])))
        for opening in (0., 18., 35.):
            shape = KarmanTrefftz(dict(cfg, trailing_angle=opening))
            upper, lower = shape.physical(np.exp(1j*np.array([.0002, -.0002]))) - shape.physical(1.)
            self.assertAlmostEqual(abs(np.rad2deg(np.angle(upper/lower))), opening, delta=.02)
        cusp = KarmanTrefftz(dict(cfg, trailing_angle=0))
        zeta = cusp.center + (1-cusp.center)*circle
        np.testing.assert_allclose(cusp.physical(circle), cusp.offset+cusp.scale*(zeta+1/zeta))
        symmetric = KarmanTrefftz(dict(cfg, camber=0, incidence=0))
        z = symmetric.physical(circle) - cfg["cy"]*1j
        np.testing.assert_allclose(z, z[::-1].conj(), atol=1e-10)
        for key, value in (("camber", -.08), ("thickness", .2), ("incidence", -7), ("trailing_angle", 0)):
            alt = KarmanTrefftz(dict(cfg, **{key: value}))
            self.assertGreater(np.max(abs(alt.physical(circle)-foil.physical(circle))), .001)

    def test_graded_meshes(self):
        from obstacle_mesh import obstacle_quad_mesh, obstacle_tri_mesh
        # Classify boundary faces independently of the generator's numbering.
        for shape in ("cylinder", "ellipse", "square", "rectangle", "triangle", "karman-trefftz"):
            p = dict(scenario="obstruction", geo_type=shape, L=4., H=1., cx=1.7, cy=.46,
                     chord=.7, camber=-.1, incidence=10., trailing_angle=0., nx=35, ny=17, total_steps=3)
            with self.subTest(shape=shape):
                x, y, quad, checker = obstacle_quad_mesh(shape, p, p["nx"], p["ny"])
                np.testing.assert_equal(checker[quad], -np.roll(checker[quad],1,axis=1))
                tx, ty, tri, nt = obstacle_tri_mesh(shape, p, p["nx"], p["ny"])
                for px, py, cells in ((tx,ty,tri.triangles), (x,y,quad)):
                    xy = np.column_stack((px,py))[cells]
                    v = np.roll(xy,-1,axis=1)-xy
                    w = np.roll(v,-1,axis=1)
                    jac = v[:,:,0]*w[:,:,1] - v[:,:,1]*w[:,:,0]
                    self.assertTrue((jac>0).all())
                    areas = jac[:,0]/2 if cells.shape[1]==3 else (jac[:,0]+jac[:,2])/2
                    analytic_area = {"cylinder": np.pi*.2**2, "ellipse": np.pi*.24*.15,
                                     "square": .36**2, "rectangle": .36*.30, "triangle": .36*.30/2}
                    if shape in analytic_area:
                        measured = p["L"]*p["H"]-areas.sum()
                        self.assertAlmostEqual(measured, analytic_area[shape], delta=.006*analytic_area[shape])
                    centers = xy.mean(axis=1)
                    close = np.linalg.norm(centers-[p["cx"],p["cy"]],axis=1) < .45
                    far = abs(centers[:,0]-p["cx"])>1.
                    self.assertLess(np.median(areas[close]), .65*np.median(areas[far]))
                    edges = np.stack((cells,np.roll(cells,-1,axis=1)),axis=-1).reshape(-1,2)
                    unique, count = np.unique(np.sort(edges,axis=1),axis=0,return_counts=True)
                    self.assertTrue((count<=2).all())
                    boundary = unique[count==1]
                    exterior = ((px[boundary]==0).all(axis=1) | (px[boundary]==p["L"]).all(axis=1)
                                | (py[boundary]==0).all(axis=1) | (py[boundary]==p["H"]).all(axis=1))
                    wall, degree = np.unique(boundary[~exterior],return_counts=True)
                    self.assertTrue((degree==2).all())
                    self.assertEqual(len(px)-len(unique)+len(cells), 0)  # one hole
                    if cells.shape[1]==3:
                        np.testing.assert_equal(wall,np.arange(len(px)-nt,len(px)))
                f = asyncio.run(NS.solve_navier_stokes(p))
                self.assertTrue(np.isfinite(f["pressure"]).all())
                np.testing.assert_equal(f["vx"][wall],0.)
                np.testing.assert_equal(f["vy"][wall],0.)
                self.assertAlmostEqual(f["metrics"]["Qin"],f["metrics"]["Qout"],places=10)
                self.assertLess(f["metrics"]["div_weak_inf"],1e-9)
        for make in (obstacle_tri_mesh, obstacle_quad_mesh):
            with self.assertRaises(ValueError):
                make("karman-trefftz",dict(p,cx=.1,chord=1.),35,17)

    def test_ns_default_meshes_with_changed_domains(self):
        for case, dims in {
            "cavity": (1.2, 1.1), "poiseuille": (5., .6),
            "backward-step": (8., 2.4), "obstruction": (5., 1.2),
        }.items():
            with self.subTest(case=case):
                f = asyncio.run(NS.solve_navier_stokes(dict(scenario=case, L=dims[0], H=dims[1], total_steps=2)))
                self.assertEqual(f["step"], 2)
                self.assertTrue(np.isfinite(f["pressure"]).all())
                np.testing.assert_allclose([f["X"].max(), f["Y"].max()], dims)
                self.assertLess(f["metrics"]["div_weak_inf"], 1e-9)


if __name__ == "__main__":
    unittest.main(verbosity=2)

#!/usr/bin/env python3
"""Check FEM node/element counts and the documented RAM storage model."""
import asyncio
from io import BytesIO
import unittest
import numpy as np
from scipy.sparse import csr_matrix, eye
from scipy.sparse.linalg import splu
from matplotlib.tri import Triangulation
from validate_minervamesh_flows import TP, NS
from fem_stats import FEMStats, field, storage_bytes, active_triangles


class DiscretizationStats(unittest.TestCase):
    def test_frame_buffer_storage_before_and_after_close(self):
        with BytesIO(b'frame') as buf:
            self.assertEqual(storage_bytes({'buf': buf}), 5)
        self.assertEqual(storage_bytes({'buf': buf}), 0)

    def test_array_views_share_storage(self):
        a = np.zeros((40, 30))
        self.assertEqual(storage_bytes(a, a[:, :4], {'same': a.T}), a.nbytes)
        self.assertEqual(storage_bytes(a, a.copy()), 2*a.nbytes)

    def test_sparse_storage_uses_nonzeros_and_counts_lu(self):
        a = csr_matrix(np.diag(np.arange(1., 51.)))
        self.assertEqual(storage_bytes(a), a.data.nbytes+a.indices.nbytes+a.indptr.nbytes)
        self.assertLess(storage_bytes(a), 50*50*8)
        lu = splu(eye(50, format='csc'))
        self.assertGreater(storage_bytes(lu), 50*8)
        self.assertEqual(storage_bytes(a, lu), storage_bytes(a)+storage_bytes(lu))

    def test_masked_elements_are_not_counted(self):
        tri = Triangulation([0, 1, 1, 0], [0, 0, 1, 1], [[0, 1, 2], [0, 2, 3]])
        self.assertEqual(active_triangles(tri), 2)
        tri.set_mask([True, False])
        self.assertEqual(active_triangles(tri), 1)

    def test_derived_fields_and_markers_are_not_unknowns(self):
        stats = FEMStats(10, [field('velocity', 20, 2), field('pressure', 10),
                             field('interface', 16, 2, 'markers'), field('cp', 10, role='derived')])
        self.assertEqual(stats.sample(publish=False)['dofs'], 50)

    def test_retained_images_increase_the_peak_estimate(self):
        stats = FEMStats(4, [field('temperature', 5)])
        data = np.zeros(5)
        initial = stats.sample(data, pixels=1000, publish=False)['ram_bytes']
        frames = [np.zeros((20, 20, 4), dtype=np.uint8) for _ in range(5)]
        later = stats.sample(data, frames, pixels=1000, publish=False)['ram_bytes']
        self.assertGreater(later, initial)
        self.assertEqual(stats.sample(data, publish=False)['ram_bytes'], later)

    def test_quad5_counts_follow_the_actual_mesh_and_refinement(self):
        base = None
        for factor in (1., 1.5):
            f = next(TP.simulate_planar('staticDroplet', refinement=factor))
            stats = f['discretization']; fields = {v['key']: v for v in stats['fields']}
            self.assertEqual(stats['elements'], len(f['IEN']))
            self.assertEqual(fields['velocity']['points'], len(f['X']))
            self.assertEqual(fields['pressure']['points'], len(f['pressure']))
            self.assertEqual(fields['interface']['points'], len(f['front']))
            self.assertEqual(stats['dofs'], 2*len(f['X'])+len(f['pressure']))
            if base is not None:
                self.assertGreater(stats['ram_bytes'], base['ram_bytes'])
            base = stats
        f = asyncio.run(NS.solve_navier_stokes(dict(scenario='cavity', nx=9, ny=11, total_steps=1)))
        stats = f['discretization']
        self.assertEqual(stats['elements'], 80)
        self.assertEqual(stats['dofs'], 2*(99+80)+99)
        self.assertLess(stats['systems']['reduced'], stats['dofs'])


if __name__ == '__main__':
    unittest.main(verbosity=2)

"""FEM discretization counts and an explicitly modelled RAM estimate.

Counts use the actual assembled mesh. Memory is the largest sampled storage of
numerical arrays, sparse matrices, LU factors and retained image arrays, plus
explicit solver/rendering workspace and 50% reserve. It is not process RSS and
excludes the Python/Pyodide runtime, libraries, browser and allocator overhead.
The helper does not import browser APIs outside PyScript.
"""
import io
import json
import sys
import numpy as np


def storage_bytes(*objects):
    """Count reachable numerical buffers once, including shared ndarray views."""
    seen = set()

    def size(value):
        if value is None or id(value) in seen:
            return 0
        seen.add(id(value))
        if isinstance(value, np.ndarray):
            root = value
            while isinstance(root.base, np.ndarray):
                root = root.base
            if root is not value:
                return size(root)
            if root.dtype.hasobject:
                return root.nbytes + sum(size(v) for v in root.flat)
            return root.nbytes
        if isinstance(value, (bytes, bytearray, str)):
            return len(value) * (2 if isinstance(value, str) else 1)
        if isinstance(value, io.BytesIO):
            return 0 if value.closed else value.getbuffer().nbytes
        if isinstance(value, dict):
            return sum(size(v) for v in value.values())
        if isinstance(value, (tuple, list)):
            return sum(size(v) for v in value)
        module = type(value).__module__
        if type(value).__name__ == "SuperLU" and hasattr(value, "nnz"):
            # SuperLU internal factors: values + indices, pointers and permutations.
            return int(value.nnz)*12 + (6*value.shape[0]+2)*4
        if module.startswith("scipy.sparse"):
            return sum(size(getattr(value, attr, None)) for attr in ("data", "indices", "indptr", "row", "col", "rows"))
        if module in ("quad5_plot", "flow_forces"):
            return size(vars(value))
        return 0

    return sum(size(obj) for obj in objects)


def field(key, points, components=1, role="unknown"):
    return dict(key=key, points=int(points), components=int(components), role=role)


class FEMStats:
    def __init__(self, elements, fields, *, kind="line", key="main", systems=None):
        self.elements = int(elements)
        self.fields = fields
        self.kind, self.key = kind, key
        self.systems = systems or {}
        self.peak_storage = self.peak_estimate = 0
        self.data = None

    def sample(self, *objects, workspace=0, pixels=0, image_bytes=0, publish=True):
        stored = storage_bytes(*objects)
        # Three RGBA buffers cover the current raster, conversion and display.
        work = int(workspace) + int(pixels)*12 + int(image_bytes)
        self.peak_storage = max(self.peak_storage, stored)
        self.peak_estimate = max(self.peak_estimate, int(np.ceil(1.5*(stored+work))))
        self.data = dict(key=self.key, elements=self.elements, kind=self.kind, fields=self.fields,
                         dofs=sum(f["points"]*f["components"] for f in self.fields if f["role"] == "unknown"),
                         systems={k: int(v) for k, v in self.systems.items()},
                         storage_bytes=self.peak_storage, ram_bytes=self.peak_estimate)
        if publish and sys.platform == "emscripten":
            import js
            bridge = getattr(js, "mmFemStats", None)
            if bridge is not None:
                bridge.update(json.dumps(self.data))
        return self.data


def active_triangles(triang):
    return len(triang.triangles) if triang.mask is None else int(np.count_nonzero(~triang.mask))


def sparse_workspace(matrix):
    """Allow 10 times CSR storage when an ephemeral sparse LU is not retained.

    This is a fill-in allowance, not a bound; actual LU storage is used instead
    when the solver retains a factor object (the two QUAD5 modules).
    """
    return 10*storage_bytes(matrix)


def figure_pixels(fig):
    return int(np.prod(np.ceil(fig.get_size_inches()*fig.dpi)))

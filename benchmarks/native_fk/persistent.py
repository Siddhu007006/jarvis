"""Reusable native FK buffers for experiments; never publishes production poses."""
import ctypes
from types import MappingProxyType

from BlackPrince.ues.anatomy import Transform
from benchmarks.native_fk.compare import load_native


class PersistentFK:
    def __init__(self, anatomy, dll):
        self.anatomy = anatomy
        self.names = tuple(anatomy.segments)
        self.indices = {name: i for i, name in enumerate(self.names)}
        n = len(self.names)
        parent = (ctypes.c_int * n)(*(-1 if anatomy.segments[k].parent is None else
                                      self.indices[anatomy.segments[k].parent] for k in self.names))
        rest = (ctypes.c_double * (n * 7))(*(x for k in self.names for x in
                    anatomy.segments[k].rest.position_m + anatomy.segments[k].rest.orientation_xyzw))
        self.library, _ = load_native(dll)
        self.create = self.library.ues_state_create
        self.create.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_double), ctypes.c_size_t]
        self.create.restype = ctypes.c_void_p
        self.update = self.library.ues_state_update
        self.update.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int),
                                ctypes.POINTER(ctypes.c_double), ctypes.c_size_t]
        self.update.restype = ctypes.c_int
        self.pose = self.library.ues_state_pose
        self.pose.argtypes = [ctypes.c_void_p]
        self.pose.restype = ctypes.POINTER(ctypes.c_double)
        self.destroy = self.library.ues_state_destroy
        self.destroy.argtypes = [ctypes.c_void_p]
        self.destroy.restype = None
        self.handle = self.create(parent, rest, n)
        if not self.handle:
            raise ValueError("Native FK rejected skeleton")
        self.batch_indices = (ctypes.c_int * n)()
        self.batch_deltas = (ctypes.c_double * (4*n))()

    def forward(self, rotations):
        if not self.handle:
            raise RuntimeError("Native FK has been closed")
        if not rotations.keys() <= self.anatomy.preview:
            raise ValueError("FK delta includes an unsupported or unknown joint")
        ordered = sorted((self.indices[name], q) for name, q in rotations.items())
        for i, (index, q) in enumerate(ordered):
            if type(q) not in (tuple, list) or len(q) != 4:
                raise ValueError("Invalid quaternion")
            self.batch_indices[i] = index
            for j, value in enumerate(q):
                if type(value) not in (int, float):
                    raise ValueError("Invalid quaternion component")
                self.batch_deltas[4*i+j] = value
        rc = self.update(self.handle, self.batch_indices, self.batch_deltas, len(ordered))
        if rc:
            raise ValueError(f"Native FK rejected batch ({rc})")
        raw = self.pose(self.handle)
        return MappingProxyType({name: Transform(tuple(raw[7*i+j] for j in range(3)),
                                                 tuple(raw[7*i+j] for j in range(3, 7)))
                                 for i, name in enumerate(self.names)})

    def close(self):
        if self.handle:
            self.destroy(self.handle)
            self.handle = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

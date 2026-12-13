"""Preview-only breathing through a bounded bind-space chest field."""
import numpy as np


def _smooth(x):
    x = np.clip(x, 0., 1.)
    return x*x*(3. - 2.*x)


def breath_offsets(vertices, support):
    """Shape a lower-rib expansion with a smaller upper-chest lift."""
    x, y, z = np.asarray(vertices).T
    weight = (_smooth((z - 1.175) / .090) * _smooth((1.445 - z) / .055)
              * _smooth((.205 - abs(x)) / .080) * _smooth((.085 - y) / .060)
              * np.asarray(support))
    radial = np.column_stack((.024*x, .028*(y + .015), .0027 * np.ones_like(z)))
    return weight[:, None] * radial


class CoreBreathingSurface:
    """Owns the disposable torso channels beside the oral/ocular scratch surface."""
    def __init__(self, rig, meshes):
        self.channels = []
        self._preview_bases = []
        self._previous = None
        try:
            for mesh in meshes:
                restore = rig.matrix_world.inverted() @ mesh.matrix_world
                inv = restore.inverted().to_3x3()
                groups = {g.index for g in mesh.vertex_groups if g.name in ("chest", "spine")}
                support = [min(1., sum(g.weight for g in v.groups if g.group in groups))
                           for v in mesh.data.vertices]
                from mathutils import Vector
                neutral = (mesh.data.shape_keys.reference_key.data if mesh.data.shape_keys
                           else mesh.data.vertices)
                vectors = np.array([tuple(restore @ v.co) for v in neutral])
                offsets = breath_offsets(vectors, support)
                if not np.any(offsets):
                    raise ValueError(f"No weighted breathing support on {mesh.name}.")
                if mesh.data.shape_keys is None:
                    self._preview_bases.append((mesh, mesh.shape_key_add(name="Basis")))
                key = mesh.shape_key_add(name="UES Core breathing (review only)", from_mix=False)
                self.channels.append((mesh, key))
                for point, offset in zip(key.data, offsets, strict=True):
                    point.co += inv @ Vector(offset)
        except BaseException:
            self.close()
            raise

    def update(self, motor):
        level = motor.kinematics.anatomy.breath(motor.state)
        if level != self._previous:
            for _, key in self.channels:
                key.value = level
            self._previous = level

    def close(self):
        for mesh, key in reversed(self.channels):
            mesh.shape_key_remove(key)
        self.channels.clear()
        for mesh, key in reversed(self._preview_bases):
            mesh.shape_key_remove(key)
        self._preview_bases.clear()

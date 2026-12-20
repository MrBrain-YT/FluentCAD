"""Express a staged rigid component pose in another coordinate frame.

Changing the input basis is not a new movement. The captured history remains an
exact root-space transform, so opening the project does not depend on editor
preferences or a named coordinate system continuing to exist.
"""

from dataclasses import dataclass

import build123d as cad

from UI.model.component_rigid_motion import RootRigidMotion


def _basis_rotation(frame):
    return cad.Plane(origin=(0., 0., 0.), x_dir=frame.x_dir, z_dir=frame.z_dir).location


@dataclass(frozen=True)
class MotionCoordinates:
    offset: tuple
    angles: tuple
    pivot: tuple


def coordinates_in_frame(motion, frame):
    if frame is None:
        return MotionCoordinates(motion.translation, motion.rotation, motion.pivot)
    basis = _basis_rotation(frame)
    inverse = basis.inverse()
    rotation = inverse * cad.Rot(*motion.rotation) * basis
    offset = cad.Vertex(*motion.translation).moved(inverse).center()
    pivot = frame.to_local_coords(cad.Vector(*motion.pivot))
    return MotionCoordinates(tuple(offset), tuple(rotation.orientation), tuple(pivot))


def motion_in_root(values, frame):
    if frame is None:
        return RootRigidMotion(values.offset, values.angles, values.pivot)
    basis = _basis_rotation(frame)
    rotation = basis * cad.Rot(*values.angles) * basis.inverse()
    offset = cad.Vertex(*values.offset).moved(basis).center()
    pivot = frame.from_local_coords(cad.Vector(*values.pivot))
    return RootRigidMotion(tuple(offset), tuple(rotation.orientation), tuple(pivot))

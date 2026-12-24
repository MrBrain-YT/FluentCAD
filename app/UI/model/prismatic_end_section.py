"""Find a real interior footprint of a solid bounded by two oblique ends."""
from itertools import combinations
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Bnd import Bnd_Box
from OCP.Standard import Standard_Failure

from UI.model.prismatic_face_offset import _proved_side

_ANGLE_TOL = 1.e-9
_MAX_AXES = 96


def _wall_direction(face):
    if face.geom_type not in (cad.GeomType.CYLINDER, cad.GeomType.EXTRUSION):
        return None
    support = BRepAdaptor_Surface(face.wrapped, True)
    source = (support.Cylinder().Axis().Direction() if face.geom_type == cad.GeomType.CYLINDER
              else support.Direction())
    return cad.Vector(source.Coord())


def _canonical_axis(value):
    axis = value.normalized()
    # Canonicalize sign, not topology. Use the first reliable coordinate;
    # either sign produces the same transverse section.
    significant = next(c for c in axis if abs(c) > _ANGLE_TOL)
    return axis if significant > 0 else -axis


def _inferred_axes(faces):
    axes = []
    normals = tuple(face.normal_at().normalized() for face in faces if face.geom_type == cad.GeomType.PLANE)

    def offer(vector):
        if vector is None or vector.length <= _ANGLE_TOL:
            return
        axis = _canonical_axis(vector)
        if all(axis.cross(old).length > _ANGLE_TOL for old in axes):
            axes.append(axis)
            if len(axes) > _MAX_AXES:
                raise ValueError('The stock has too many candidate extrusion directions.')

    for face in faces:
        offer(_wall_direction(face))
    for left, right in combinations(normals, 2):
        offer(left.cross(right))
    return axes


def _interval(face, frame):
    bounds = Bnd_Box()
    local = frame.to_local_coords(face)
    BRepBndLib.AddOptimal_s(local.wrapped, bounds, False, False)
    if bounds.IsVoid() or bounds.IsOpen():
        raise ValueError('The oblique end has no finite axial bounds.')
    _, _, low, _, _, high = bounds.Get()
    if not (math.isfinite(low) and math.isfinite(high) and low <= high):
        raise ValueError('The oblique end has no finite axial bounds.')
    return low, high


def _section_footprint(body, frame, station, tolerance):
    origin = frame.origin + station*frame.z_dir
    plane = cad.Plane(origin, x_dir=frame.x_dir, z_dir=frame.z_dir)
    copier = BRepBuilderAPI_Copy(body.wrapped, True, False)
    if not copier.IsDone() or copier.Shape().IsNull():
        raise ValueError('Could not isolate the solid before reading its interior section.')
    side = cad.Solid(copier.Shape()).split(plane, keep=cad.Keep.BOTTOM)
    parts = tuple(side.solids()) if side is not None else ()
    if len(parts) != 1 or not parts[0].is_valid:
        raise ValueError('The common interior section did not bound one solid.')
    candidates = [face for face in parts[0].faces()
                  if face.geom_type == cad.GeomType.PLANE and face.normal_at().dot(frame.z_dir) > 1.-1.e-9
                  and abs((face.center()-origin).dot(frame.z_dir)) <= tolerance]
    if len(candidates) != 1:
        raise ValueError('The common interior section is not one complete planar footprint.')
    return candidates[0]


def oblique_end_footprints(body, faces, tolerance, selected):
    """Propose native interior sections; the caller must prove full solid equivalence."""
    for axis in _inferred_axes(faces):
        nonwalls = [face for face in faces if not _proved_side(face, axis)]
        if len(nonwalls) != 2 or any(face.geom_type != cad.GeomType.PLANE for face in nonwalls):
            continue
        # A skewed parallelepiped can have several true extrusion
        # descriptions. Only descriptions of the picked end are eligible.
        if not any(face.is_same(selected) for face in nonwalls):
            continue
        low, high = sorted(nonwalls, key=lambda face: face.normal_at().dot(axis))
        lo_dot, hi_dot = low.normal_at().dot(axis), high.normal_at().dot(axis)
        if not (-1.+1.e-10 < lo_dot < -1.e-3 and 1.e-3 < hi_dot < 1.-1.e-10):
            continue
        if len(low.inner_wires()) != len(high.inner_wires()):
            continue
        if not math.isclose(low.area*-lo_dot, high.area*hi_dot, rel_tol=5.e-8, abs_tol=tolerance**2):
            continue
        frame = cad.Plane(body.center(cad.CenterOf.MASS), z_dir=axis)
        try:
            _, last_lower = _interval(low, frame)
            first_upper, _ = _interval(high, frame)
            if first_upper-last_lower <= 80.*tolerance:
                continue
            footprint = _section_footprint(body, frame, (last_lower+first_upper)*.5, tolerance)
            if (len(footprint.inner_wires()) != len(low.inner_wires())
                    or not math.isclose(footprint.area, high.area*hi_dot, rel_tol=5.e-8, abs_tol=tolerance**2)):
                continue
        except (ValueError, RuntimeError, Standard_Failure):
            continue
        yield axis, (low, high), footprint

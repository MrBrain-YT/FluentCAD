"""Move one or two prismatic ends against their unchanged lateral supports."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBndLib import BRepBndLib
from OCP.Bnd import Bnd_Box
from OCP.Standard import Standard_Failure
from scipy.spatial.transform import Rotation

from UI.model.move_planar_faces import _triple
from UI.model.prismatic_face_offset import _area_and_topology, _proved_side, _solid_boolean
from UI.model.prismatic_end_section import oblique_end_footprints
from UI.model.replace_face import MAX_REPLACE_FACES
from UI.model.replace_spline_cap import _stock_profile

MOVE_PRISMATIC_ENDS = 'move_prismatic_end_planes'
MOVE_PRISMATIC_ENDS_ARCHIVE = 585
_HEIGHT_LIMIT = 1.e6


@dataclass(frozen=True)
class PrismaticEndMotion:
    index: int
    translation: tuple
    rotation: tuple
    pivot: tuple


@dataclass(frozen=True)
class _Height:
    intercept: float
    gradient: cad.Vector

    def __sub__(self, other):
        return _Height(self.intercept - other.intercept, self.gradient - other.gradient)

    def extrema(self, base, anchor, direction):
        scale = self.gradient.length
        if scale <= 1e-12:
            return self.intercept, self.intercept
        frame = cad.Plane(anchor, x_dir=self.gradient / scale, z_dir=direction)
        bounds = Bnd_Box()
        BRepBndLib.AddOptimal_s(frame.to_local_coords(base).wrapped, bounds, False, False)
        if bounds.IsVoid() or bounds.IsOpen():
            raise ValueError('The reviewed extrusion footprint has no finite bounds.')
        x0, _, _, x1, _, _ = bounds.Get()
        return self.intercept + x0 * scale, self.intercept + x1 * scale


def _plane_for_motion(face, row):
    translation = cad.Vector(_triple(row.translation, 'translation', _HEIGHT_LIMIT))
    pivot = cad.Vector(_triple(row.pivot, 'pivot', 1e8))
    rotation = Rotation.from_euler('xyz', _triple(row.rotation, 'rotation', 360.), degrees=True)
    original = cad.Plane(face)
    point = pivot + cad.Vector(rotation.apply(tuple(original.origin - pivot))) + translation
    normal = cad.Vector(rotation.apply(tuple(face.normal_at().normalized())))
    x_dir = cad.Vector(rotation.apply(tuple(original.x_dir)))
    return cad.Plane(point, x_dir=x_dir, z_dir=normal)


def _cap_height(plane, anchor, direction, sense):
    dot = plane.z_dir.dot(direction)
    if dot * sense <= 1e-3:
        raise ValueError('A moved end cannot turn inward or become parallel to the extrusion walls.')
    return _Height((plane.origin - anchor).dot(plane.z_dir) / dot, direction - plane.z_dir / dot)


def _single_valid_solid(shape):
    pieces = tuple(shape.solids()) if shape is not None else ()
    if len(pieces) != 1 or not pieces[0].is_valid or len(pieces[0].shells()) != 1:
        raise ValueError('The changed end planes did not leave exactly one closed solid.')
    return pieces[0]


def _find_cap(faces, plane, area, direction, holes, tolerance):
    verified = [face for face in faces if face.geom_type == cad.GeomType.PLANE
                and face.normal_at().dot(plane.z_dir) > 1.-1.e-9
                and abs((face.center() - plane.origin).dot(plane.z_dir)) <= tolerance]
    if len(verified) != 1:
        raise ValueError('The rebuilt end must lie on the reviewed plane with the original outward side.')
    cap, = verified
    if (len(cap.inner_wires()) != holes
            or not math.isclose(cap.area * abs(plane.z_dir.dot(direction)), area, rel_tol=5.e-8, abs_tol=tolerance**2)):
        raise ValueError('The rebuilt end did not preserve the original extrusion footprint and holes.')
    return cap


def _verify_lateral_incidence(lower, upper, faces, direction):
    sides = [face for face in faces if not face.is_same(lower) and not face.is_same(upper)]
    if not sides or any(not _proved_side(face, direction) for face in sides):
        raise ValueError('The end movement did not preserve the original lateral supports.')
    for cap in (lower, upper):
        supported = set()
        for edge in cap.edges():
            hits = [i for i, face in enumerate(sides) if any(edge.is_same(candidate) for candidate in face.edges())]
            if len(hits) != 1:
                raise ValueError('Every moved cap edge must have one surviving original side wall.')
            supported.add(hits[0])
        if len(supported) != len(sides):
            raise ValueError('An original side wall did not survive between both reviewed ends.')


@dataclass(frozen=True)
class _EndStock:
    caps: tuple
    normal: cad.Vector
    tolerance: float
    face_count: int
    section: cad.Face | None = None

    @property
    def footprint(self):
        return self.section if self.section is not None else self.caps[0]


def _outward_plane(face):
    plane = cad.Plane(face)
    if plane.z_dir.dot(face.normal_at()) < 0:
        return cad.Plane(plane.origin, x_dir=plane.x_dir, z_dir=-plane.z_dir)
    return plane


def _same_outward_plane(first, second, tol):
    outward = first.normal_at()
    return ((outward - second.normal_at()).length <= 1.e-8
            and abs((first.center() - second.center()).dot(outward)) <= tol)


def _build_certified_stock(proof, planes):
    bottom, direction, tol = proof.footprint, proof.normal, proof.tolerance
    anchor = bottom.center(cad.CenterOf.MASS)
    low, high = (_cap_height(plane, anchor, direction, sense)
                 for plane, sense in zip(planes, (-1, 1), strict=True))
    min_height, _ = low.extrema(bottom, anchor, direction)
    _, max_height = high.extrema(bottom, anchor, direction)
    gap = high - low
    min_gap, _ = gap.extrema(bottom, anchor, direction)
    if not all(math.isfinite(z) and abs(z) <= _HEIGHT_LIMIT for z in (min_height, max_height, min_gap)):
        raise ValueError('The reviewed end movement is outside the supported extrusion bounds.')
    if min_gap <= 20.*tol:
        raise ValueError('The changed end planes cross or touch within the original footprint.')

    margin = max(40.*tol, 1.e-5)
    try:
        start = bottom.moved(cad.Location(direction * (min_height - margin)))
        blank = cad.Solid.extrude(start, direction * (max_height - min_height + 2.*margin))
        keep = _single_valid_solid(blank.split(planes[0], keep=cad.Keep.BOTTOM))
        result = _single_valid_solid(keep.split(planes[1], keep=cad.Keep.BOTTOM))
        faces = tuple(result.faces())
        expected = bottom.area * gap.intercept
        if (len(faces) != proof.face_count
                or not math.isclose(result.volume, expected, rel_tol=5.e-8, abs_tol=1.e-7)):
            raise ValueError('The changed ends did not preserve the reviewed prismatic topology and volume.')
        caps = tuple(_find_cap(faces, plane, bottom.area, direction, len(bottom.inner_wires()), tol) for plane in planes)
        _verify_lateral_incidence(*caps, faces, direction)
        return result, caps
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('OpenCascade could not rebuild the moved prismatic ends.') from exc


def _certify_existing_stock(body, faces, proof):
    lower, upper = proof.caps
    tol = proof.tolerance
    try:
        _verify_lateral_incidence(lower, upper, faces, proof.normal)
        witness, caps = _build_certified_stock(proof, tuple(_outward_plane(face) for face in proof.caps))
        if not all(_area_and_topology(regenerated, source, tol)
                   for regenerated, source in zip(caps, proof.caps, strict=True)):
            return False
        if not math.isclose(witness.volume, body.volume, rel_tol=5.e-8, abs_tol=1.e-7):
            return False
        intersection = _solid_boolean(BRepAlgoAPI_Common, body, witness)
        return math.isclose(intersection.volume, body.volume, rel_tol=5.e-8, abs_tol=1.e-7)
    except (ValueError, RuntimeError, Standard_Failure):
        return False


def _previously_tilted_stock(body, selected):
    faces = tuple(body.faces())
    if not isinstance(body, cad.Solid) or not body.is_valid or len(body.shells()) != 1 or len(faces) > 64:
        raise ValueError('Choose a single closed extrusion with a complete perpendicular footprint.')
    tolerance = max(2.e-7, 1.e-9*body.bounding_box().size.length)
    planar = [face for face in faces if face.geom_type == cad.GeomType.PLANE]
    verified = []
    for base in planar:
        direction = -base.normal_at().normalized()
        unaligned = [face for face in faces if not face.is_same(base) and not _proved_side(face, direction)]
        if len(unaligned) != 1:
            continue
        end, = unaligned
        if not (selected.is_same(base) or selected.is_same(end)):
            continue
        if end.geom_type != cad.GeomType.PLANE or len(base.inner_wires()) != len(end.inner_wires()):
            continue
        axial = direction.dot(end.normal_at())
        if not 1.e-3 < axial < 1.-1.e-10:
            # The legacy perpendicular recipe owns the untilted case.
            continue
        if not math.isclose(end.area * axial, base.area, rel_tol=5.e-8, abs_tol=tolerance**2):
            continue
        proof = _EndStock((base, end), direction, tolerance, len(faces))
        if _certify_existing_stock(body, faces, proof):
            verified.append(proof)
    if not verified:
        for direction, caps, footprint in oblique_end_footprints(body, faces, tolerance, selected):
            proof = _EndStock(caps, direction, tolerance, len(faces), footprint)
            if _certify_existing_stock(body, faces, proof):
                verified.append(proof)
    if len(verified) != 1:
        raise ValueError('The inclined stock needs one provable perpendicular footprint and uninterrupted walls.')
    return verified[0]


def _stock_for_end_move(body, selected):
    try:
        regular = _stock_profile(body, selected)
    except ValueError as regular_error:
        try:
            return _previously_tilted_stock(body, selected)
        except ValueError:
            raise regular_error from None
    return _EndStock(regular.caps, regular.normal, regular.tolerance, len(regular.faces))


def _move_ends_on_prism(body, jobs):
    if not 1 <= len(jobs) <= 2:
        raise ValueError('Choose one end or two opposing ends of each uniform extrusion.')
    chosen, _ = jobs[0]
    proof = _stock_for_end_move(body, chosen)
    planes = [_outward_plane(face) for face in proof.caps]
    modified = set()
    for face, motion in jobs:
        indices = [index for index, original in enumerate(proof.caps)
                   if _same_outward_plane(face, original, proof.tolerance)]
        if len(indices) != 1 or indices[0] in modified:
            raise ValueError('The selected supports are not distinct opposite ends of this extrusion.')
        index, = indices
        moved = _plane_for_motion(face, motion)
        previous = planes[index]
        if (previous.z_dir.dot(moved.z_dir) > 1.-1.e-12
                and abs((moved.origin - previous.origin).dot(previous.z_dir)) <= proof.tolerance):
            raise ValueError('A selected end movement leaves its support plane unchanged.')
        modified.add(index)
        planes[index] = moved
    result, caps = _build_certified_stock(proof, planes)
    for index in {0, 1} - modified:
        if not _area_and_topology(caps[index], proof.caps[index], proof.tolerance):
            raise ValueError('The unselected end changed during the movement.')
    return result


def review_end_motions(source, motions, move_body):
    if source is None or not source.is_valid or not hasattr(source, 'solids'):
        raise ValueError('Moving prismatic ends requires valid solid bodies.')
    faces, bodies = tuple(source.faces()), tuple(source.solids())
    motions = tuple(motions)
    if not 1 <= len(motions) <= MAX_REPLACE_FACES:
        raise ValueError('Select distinct planar ends to move.')
    seen, jobs = set(), {}
    for motion in motions:
        i = motion.index
        if type(i) is not int or not 0 <= i < len(faces) or i in seen or faces[i].geom_type != cad.GeomType.PLANE:
            raise ValueError('Select distinct planar ends to move.')
        seen.add(i)
        face = faces[i]
        owners = [index for index, body in enumerate(bodies) if any(face.is_same(other) for other in body.faces())]
        if len(owners) != 1:
            raise ValueError('Each moved end must belong to exactly one solid.')
        jobs.setdefault(owners[0], []).append((face, motion))
    output = [move_body(body, jobs[i]) if i in jobs else body for i, body in enumerate(bodies)]
    result = cad.Part(output)
    solids = tuple(result.solids())
    if (not result.is_valid or len(solids) != len(bodies)
            or any(not candidate.is_same(actual) for candidate, actual in zip(output, solids, strict=True))):
        raise ValueError('Prismatic End Move did not preserve the reviewed solid list.')
    return result, tuple(sorted(jobs))


def review_prismatic_end_motions(source, motions):
    return review_end_motions(source, motions, _move_ends_on_prism)

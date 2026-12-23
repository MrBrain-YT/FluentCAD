"""Certify untouched closed round apertures inside an edited fit profile."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT

from UI.model.profiles import indexed_sketch_edges
from UI.model.split_face_review import native_face_area


_CLEARANCE = 3.e-6
_MAX_APERTURES = 12
_ROUND_APERTURES = ('circle', 'ellipse')


def is_fit_aperture(entity):
    return (entity.get('type') in _ROUND_APERTURES and not entity.get('construction')
            and 'start_angle' not in entity and 'end_angle' not in entity and not entity.get('curve_spans'))


def named_fit_aperture_wires(sketch, entities):
    holes = []
    for index, entity in enumerate(entities):
        if not is_fit_aperture(entity):
            continue
        tool = sketch.tools[index]
        native = tuple(indexed_sketch_edges(tool, tuple(sketch.plane.z_dir)))
        if (len(native) != 1 or getattr(tool, 'corner_limits', None)
                or native[0][1].geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE)
                or not native[0][1].is_closed or not native[0][1].is_valid):
            raise ValueError('A reviewed aperture needs an entire native circle or ellipse.')
        wire = cad.Wire([native[0][1]])
        if not wire.is_valid or not wire.is_closed or len(wire.edges()) != 1:
            raise ValueError('A reviewed sketch aperture no longer forms one closed native wire.')
        holes.append(wire)
    if len(holes) > _MAX_APERTURES:
        raise ValueError('Review at most twelve complete circular or elliptical fit-profile apertures.')
    return tuple(holes)


def _classified(face, witness):
    return BRepClass_FaceClassifier(face.wrapped, witness.to_pnt(), _CLEARANCE).State()


def _native_aperture_gap(first, second):
    gap = first.distance_to(second)
    return math.isfinite(gap) and gap > _CLEARANCE


def build_native_fit_region(outer, holes):
    if not holes:
        return outer
    discs, edges = [], []
    outline = outer.outer_wire()
    for hole in holes:
        edge = hole.edges()[0]
        witness = edge.position_at(.13)
        if not _native_aperture_gap(outline, hole) or _classified(outer, witness) != TopAbs_IN:
            raise ValueError('The edited contour must form one unambiguous original profile around each untouched aperture.')
        disc = cad.Face(hole)
        if not disc.is_valid:
            raise ValueError('A reviewed aperture has an invalid native interior.')
        for other, prior in zip(edges, discs, strict=True):
            if (not _native_aperture_gap(hole, prior.outer_wire()) or _classified(prior, witness) != TopAbs_OUT
                    or _classified(disc, other.position_at(.37)) != TopAbs_OUT):
                raise ValueError('Reviewed apertures cannot touch, cross or nest inside one another.')
        edges.append(edge)
        discs.append(disc)
    region = cad.Face(outline, list(holes))
    if (not region.is_valid or len(region.inner_wires()) != len(holes)
            or not math.isclose(native_face_area(region),
                                native_face_area(outer)-math.fsum(native_face_area(disc) for disc in discs),
                                rel_tol=1.e-8, abs_tol=1.e-7)):
        raise ValueError('The fit-profile edit could not preserve the native apertures.')
    return region


def _same_native_round(a, b):
    if (a.geom_type != b.geom_type or a.geom_type not in (cad.GeomType.CIRCLE,cad.GeomType.ELLIPSE)
            or not a.is_closed or not b.is_closed):
        return False
    circular = a.geom_type == cad.GeomType.CIRCLE
    a, b = BRepAdaptor_Curve(a.wrapped), BRepAdaptor_Curve(b.wrapped)
    left, right = (a.Circle(), b.Circle()) if circular else (a.Ellipse(), b.Ellipse())
    if left.Location().Distance(right.Location()) > _CLEARANCE:
        return False
    left_axis, right_axis = (obj.Axis().Direction() for obj in (left,right))
    if abs(left_axis.Dot(right_axis)) < 1.-1.e-9:
        return False
    if circular:
        return abs(left.Radius()-right.Radius()) < _CLEARANCE
    return (abs(left.MajorRadius()-right.MajorRadius()) < _CLEARANCE
            and abs(left.MinorRadius()-right.MinorRadius()) < _CLEARANCE
            and abs(left.XAxis().Direction().Dot(right.XAxis().Direction())) >= 1.-1.e-9)


def exact_fit_profile_key(sketch, directly_built, holes, expected_key):
    if (len(sketch.profiles) != 1+len(holes) or len(sketch.profile_keys) != len(sketch.profiles)
            or any(not isinstance(key,str) for key in sketch.profile_keys)
            or len(set(sketch.profile_keys)) != len(sketch.profile_keys)):
        raise ValueError('The tangent edit requires one unambiguous original profile and its untouched apertures.')
    expected = [hole.edges()[0] for hole in holes]
    area = native_face_area(directly_built)
    perimeter = math.fsum(edge.length for edge in directly_built.edges())
    answers = []
    for key, region in zip(sketch.profile_keys, sketch.profiles, strict=True):
        if expected_key is not None and key != expected_key:
            continue
        inner = [tuple(wire.edges()) for wire in region.inner_wires()]
        if len(inner) != len(expected) or any(len(edges) != 1 for edges in inner):
            continue
        matched = [{i for i, edges in enumerate(inner) if _same_native_round(aperture, edges[0])}
                   for aperture in expected]
        if any(len(options) != 1 for options in matched) or len(set().union(*matched)) != len(expected):
            continue
        if (abs(native_face_area(region)-area) <= max(2.e-6, area*1.e-8)
                and abs(math.fsum(edge.length for edge in region.edges())-perimeter) <= max(2.e-6, perimeter*1.e-8)):
            answers.append(key)
    if len(answers) != 1:
        raise ValueError('The tangent would split or omit part of the original closed boundary.')
    return answers[0]

"""Proof of a retained planar face projection and one terminal New Body pad."""
from dataclasses import dataclass
import math

import build123d as cad

from UI.model.external_replacement_projection import (
    _checked_sketch, certify_projected_vertices, verify_projected_vertices,
)
from UI.model.feature_graph import feature_dependencies
from UI.model.geometry_references import resolve_reference
from UI.model.sketch_curve_identity import same_native_planar_curve
from UI.model.sketch_links import _project_edge


@dataclass(frozen=True)
class RetainedFacePad:
    sketch_id: str
    pad_id: str
    source_id: str
    carrier: str
    reference: dict
    anchors: tuple
    section_names: tuple
    base_id: str
    body_id: str
    profile_index: int
    vertices: tuple = ()


def _pinned_reference(ref, kind, source_id, body_id):
    return (isinstance(ref, dict) and ref.get("kind") == kind and ref.get("version") == 3
            and ref.get("feature_id") == source_id and ref.get("body_id") == body_id
            and type(ref.get("body_frame", False)) is bool)


def _pinned_face(graph, source_id, reference, anchors, plane):
    shape = graph.results[source_id]
    names = graph.body_names[source_id]

    def resolve(ref, entities):
        index = resolve_reference({**ref, "track_survivors": False}, shape, source_id, body_names=names)
        return entities[index]

    if names.count(reference["body_id"]) != 1:
        return None
    try:
        face = resolve(reference, shape.faces())
        edges = shape.edges()
        found = tuple(resolve(anchor, edges) for anchor in anchors)
        owner = shape.solids()[names.index(reference["body_id"])]
    except (ValueError, IndexError):
        return None
    if (face.geom_type != cad.GeomType.PLANE or not face.is_valid
            or abs(face.normal_at().dot(plane.z_dir)) < 1. - 1.e-10
            or sum(face.is_same(owned) for owned in owner.faces()) != 1):
        return None
    existing = tuple(face.edges())
    if (len(existing) != len(found) or not all(edge.is_valid for edge in found)
            or not all(sum(a.is_same(b) for b in found) == 1 for a in existing)):
        return None
    return face


def _closed_conic_signature(edge, plane, *, on_plane):
    if (edge.geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE)
            or not edge.is_valid or not edge.is_closed):
        return None
    curve = edge.geom_adaptor()
    if abs(curve.LastParameter() - curve.FirstParameter() - math.tau) > 1.e-8:
        return None
    circular = edge.geom_type == cad.GeomType.CIRCLE
    native = curve.Circle() if circular else curve.Ellipse()
    center = plane.to_local_coords(cad.Vector(*native.Location().Coord()))
    axis = cad.Vector(*native.Axis().Direction().Coord())
    major, minor = (native.Radius(), native.Radius()) if circular else (native.MajorRadius(), native.MinorRadius())
    if (not all(math.isfinite(x) for x in center) or not 1.e-7 < minor <= major <= 1.e6
            or axis.cross(plane.z_dir).length > 1.e-8 or (on_plane and abs(center.Z) > 1.e-8)):
        return None
    main = None
    if not circular:
        if major - minor <= 1.e-8:
            return None
        main = cad.Vector(*native.XAxis().Direction().Coord())
        if abs(main.dot(plane.z_dir)) > 1.e-8:
            return None
    return cad.Vector(center.X, center.Y, 0.), major, minor, main


def _round_boundary(face, plane, *, on_plane):
    wires = (face.outer_wire(), *face.inner_wires())
    if not 1 <= len(wires) <= 4:
        return None
    boundary = []
    for wire in wires:
        edges = wire.edges()
        if len(edges) != 1 or (signature := _closed_conic_signature(edges[0], plane, on_plane=on_plane)) is None:
            return None
        boundary.append(signature)
    if len(boundary) == 1:
        return tuple(boundary)
    # The multi-loop proof uses exact circular radii for disjointness.
    # A full ellipse is supported only as one isolated complete loop.
    if any(main is not None for _, _, _, main in boundary):
        return None
    outer_center, outer_radius, _, _ = boundary[0]
    holes = boundary[1:]
    for i, (center, radius, _, _) in enumerate(holes):
        if (center - outer_center).length + radius >= outer_radius - 1.e-7:
            return None
        if any((center - other_center).length <= radius + other_radius + 1.e-7
               for other_center, other_radius, _, _ in holes[:i]):
            return None
    return tuple(boundary)


def _same_conic_boundary(first, second):
    a, b = first[3], second[3]
    return ((first[0] - second[0]).length <= 1.e-8
            and abs(first[1] - second[1]) <= 1.e-8 and abs(first[2] - second[2]) <= 1.e-8
            and (a is None and b is None or a is not None and b is not None and a.cross(b).length <= 1.e-8))


def _same_open_boundary(first, second, plane):
    """Match one exact finite line or analytic arc without wire-order assumptions."""
    if (first.geom_type != second.geom_type or first.is_closed or second.is_closed
            or not first.is_valid or not second.is_valid
            or abs(first.length - second.length) > 1.e-8
            or first.length <= 1.e-7):
        return False

    def close(t, u):
        return (first.position_at(t) - second.position_at(u)).length <= 1.e-8

    if not ((close(0., 0.) and close(1., 1.)) or (close(0., 1.) and close(1., 0.))):
        return False
    if first.geom_type == cad.GeomType.LINE:
        return True
    if first.geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE):
        return False
    fa, fb = first.geom_adaptor(), second.geom_adaptor()
    if first.geom_type == cad.GeomType.CIRCLE:
        a, b = fa.Circle(), fb.Circle()
        same_axes = abs(a.Radius() - b.Radius()) <= 1.e-8
    else:
        a, b = fa.Ellipse(), fb.Ellipse()
        axes = [cad.Vector(*item.XAxis().Direction().Coord()) for item in (a, b)]
        same_axes = (abs(a.MajorRadius() - b.MajorRadius()) <= 1.e-8
                     and abs(a.MinorRadius() - b.MinorRadius()) <= 1.e-8
                     and axes[0].cross(axes[1]).length <= 1.e-8)
    return (same_axes and a.Location().Distance(b.Location()) <= 1.e-8
            and all(cad.Vector(*item.Axis().Direction().Coord()).cross(plane.z_dir).length <= 1.e-8 for item in (a, b))
            # Opposite halves have equal length and endpoints.
            and close(.5, .5))


def _same_boundary_set(whole, expected, plane):
    if len(whole) != len(expected):
        return False
    available = list(whole)
    for edge in expected:
        locations = [i for i, current in enumerate(available) if _same_open_boundary(edge, current, plane)]
        if len(locations) != 1:
            return False
        available.pop(locations[0])
    return not available


def _mixed_round_profile(face, profile, plane, linked):
    # This route deliberately has one outline and no islands: every native
    # finite source edge, live link, and selected profile edge must match.
    if face.inner_wires() or profile.inner_wires():
        return False
    perimeter = face.outer_wire().edges()
    kinds = {edge.geom_type for edge in perimeter}
    if (not 2 <= len(perimeter) <= 12 or cad.GeomType.LINE not in kinds or len(kinds) < 2
            or kinds - {cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE}):
        return False
    try:
        expected = tuple(_project_edge(edge, plane) for edge in perimeter)
    except (ValueError, RuntimeError):
        return False
    if not all(isinstance(edge, cad.Edge) for edge in expected):
        return False
    return (profile.is_valid and abs(profile.area - face.area) <= 1.e-8 * max(1., face.area)
            and _same_boundary_set(profile.outer_wire().edges(), expected, plane)
            and _same_boundary_set([edge for _, edge in linked], expected, plane))


def _matching_profile(face, sketch, profile_index, link_names):
    linked = sketch.linked_edges
    names = tuple(name for name, _ in linked)
    if len(set(names)) != len(names) or len(sketch.profiles) != len(sketch.profile_keys):
        return False
    if not 0 <= profile_index < len(sketch.profiles):
        return False
    if len(linked) != len(face.edges()) or names != link_names:
        return False
    if all(edge.geom_type == cad.GeomType.LINE for edge in face.edges()):
        return (3 <= len(linked) <= 12 and len(sketch.profiles) == 1 and profile_index == 0
                and all(edge.is_valid and edge.geom_type == cad.GeomType.LINE for _, edge in linked))
    plane = sketch.plane
    profile = sketch.profiles[profile_index]
    expected = _round_boundary(face, plane, on_plane=False)
    if expected is None:
        return (len(sketch.profiles) == 1 and profile_index == 0
                and _mixed_round_profile(face, profile, plane, linked))
    actual = _round_boundary(profile, plane, on_plane=True)
    if (actual is None or len(expected) != len(actual)
            or not _same_conic_boundary(expected[0], actual[0])
            or not all(sum(_same_conic_boundary(hole, other) for other in actual[1:]) == 1 for hole in expected[1:])
            or abs(profile.area - face.area) > 1.e-8 * max(1., face.area)):
        return False
    projected = [_closed_conic_signature(edge, plane, on_plane=True) for _, edge in linked]
    return (len(projected) == len(expected) and all(item is not None for item in projected)
            and all(sum(_same_conic_boundary(circle, image) for image in projected) == 1 for circle in expected))


def _pad_solid(graph, base_id, pad_id, *, expected_body=None):
    """The pad must append one solid without altering or reordering any base solid."""
    baseline = graph.body_names.get(base_id, ())
    names = graph.body_names.get(pad_id, ())
    if (not baseline or len(set(baseline)) != len(baseline)
            or len(names) != len(baseline) + 1 or names[:-1] != baseline or names[-1] in baseline
            or (expected_body is not None and names[-1] != expected_body)):
        return None
    before = tuple(graph.results[base_id].solids())
    after = tuple(graph.results[pad_id].solids())
    if (len(before) != len(baseline) or len(after) != len(names)
            or not all(a.is_same(b) for a, b in zip(before, after[:-1], strict=True))):
        return None
    return after[-1] if after[-1].is_valid else None


def retained_face_pad(graph, sketch, pad, retained, solid_steps, datum_steps, prior_solid):
    if (sketch.kind != "planar_sketch" or sketch.suppressed or sketch.input_id not in datum_steps
            or set(sketch.parameters) != {"links", "entities"} or sketch.parameters["entities"] != []
            or pad.kind != "extrude" or pad.suppressed or pad.input_id != sketch.id
            or pad.id not in graph.results or graph.link_issues.get(pad.id)
            or feature_dependencies(pad) != {sketch.id, prior_solid}):
        return None
    result = _checked_sketch(graph, sketch.id, sketch.input_id, allow_points=True)
    links = sketch.parameters["links"]
    if (result is None or not isinstance(links, list) or not 1 <= len(links) <= 5
            or not all(isinstance(item, dict) and isinstance(item.get("id"), str) for item in links)
            or len({item["id"] for item in links}) != len(links)):
        return None
    faces = [item for item in links if item.get("kind") == "face"]
    if len(faces) != 1:
        return None
    link = faces[0]
    vertices = certify_projected_vertices(graph, sketch, [item for item in links if item is not link],
                                          result, retained, solid_steps)
    if vertices is None:
        return None
    if (not isinstance(link, dict) or link.get("kind") != "face" or link.get("operation") != "project"
            or set(link) != {"id", "kind", "operation", "source_id", "reference", "fallback", "anchors"}):
        return None
    source_id, reference, anchors = link["source_id"], link["reference"], link["anchors"]
    body_id = reference.get("body_id") if isinstance(reference, dict) else None
    if (not isinstance(source_id, str) or source_id not in solid_steps
            or not graph.feature_precedes(source_id, sketch.id)
            or not isinstance(body_id, str) or body_id not in retained
            or not _pinned_reference(reference, "face", source_id, body_id)
            or not isinstance(anchors, list) or not 1 <= len(anchors) <= 12
            or not all(_pinned_reference(anchor, "edge", source_id, body_id) for anchor in anchors)):
        return None
    face = _pinned_face(graph, source_id, reference, anchors, result.plane)
    prefix = f"{link['id']}:"
    names = tuple(name for name, _ in result.linked_edges)
    args = pad.parameters
    if (face is None or not all(name.startswith(prefix) for name in names)
            or set(args) != {"distance", "profile_index", "profile_key", "base_id", "operation"}
            or type(index := args["profile_index"]) is not int
            or not _matching_profile(face, result, index, names)
            or args["profile_key"] != result.profile_keys[index] or args["operation"] != "new_body"
            or args["base_id"] != prior_solid
            or type(args["distance"]) not in (int, float) or not math.isfinite(args["distance"])
            or not 1.e-7 < abs(args["distance"]) <= 1.e6 or _pad_solid(graph, prior_solid, pad.id) is None):
        return None
    return RetainedFacePad(sketch.id, pad.id, source_id, sketch.input_id, reference,
                           tuple(anchors), names, prior_solid, graph.body_names[pad.id][-1], index, vertices)


def verify_face_pad(graph, candidate, proof, encode_exact_solid):
    old = _checked_sketch(graph, proof.sketch_id, proof.carrier, allow_points=bool(proof.vertices))
    new = _checked_sketch(candidate, proof.sketch_id, proof.carrier, allow_points=bool(proof.vertices))
    if old is None or new is None or new.plane.location != old.plane.location or new.profile_keys != old.profile_keys:
        return False
    for model, result in ((graph, old), (candidate, new)):
        face = _pinned_face(model, proof.source_id, proof.reference, proof.anchors, result.plane)
        if face is None or not _matching_profile(face, result, proof.profile_index, proof.section_names):
            return False
    for (_, original), (_, rebuilt) in zip(old.linked_edges, new.linked_edges, strict=True):
        if not rebuilt.is_valid or not same_native_planar_curve(original, rebuilt, old.plane, tolerance=1.e-8):
            return False
    if not verify_projected_vertices(graph, candidate, old, new, proof.vertices):
        return False
    original = _pad_solid(graph, proof.base_id, proof.pad_id, expected_body=proof.body_id)
    rebuilt = _pad_solid(candidate, proof.base_id, proof.pad_id, expected_body=proof.body_id)
    return (original is not None and rebuilt is not None
            and encode_exact_solid(original) == encode_exact_solid(rebuilt))

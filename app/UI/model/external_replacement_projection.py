"""Review live exact edges and vertices projected from retained external geometry."""
from dataclasses import dataclass

import build123d as cad

from UI.model.geometry_references import resolve_reference
from UI.model.sketch_curve_identity import same_native_planar_curve
from UI.model.sketch_exact_orthographic import (
    EXACT_ORTHOGRAPHIC_CONIC, exact_orthographic_conic, qualifies_exact_orthographic,
)
from UI.model.sketch_links import _project_edge, _resolve_project_vertex

_PROJECTION_KEYS = frozenset({"id", "kind", "operation", "source_id", "reference", "fallback"})


@dataclass(frozen=True)
class RetainedProjection:
    sketch_id: str
    frame_id: str
    links: tuple
    vertices: tuple = ()


def _retained_native_edge(graph, source_id, reference):
    source = graph.results[source_id]
    names = graph.body_names[source_id]
    body_id = reference["body_id"]
    if names.count(body_id) != 1:
        return None
    try:
        index = resolve_reference(
            {**reference, "track_survivors": False}, source, source_id, body_names=names,
        )
        edge = source.edges()[index]
        owner = source.solids()[names.index(body_id)]
    except (ValueError, IndexError):
        return None
    if not edge.is_valid or sum(edge.is_same(owned) for owned in owner.edges()) != 1:
        return None
    return edge


def _proved_edge_projection(graph, source_id, reference, plane, image, conic):
    source = _retained_native_edge(graph, source_id, reference)
    if source is None or image is None or not image.is_valid:
        return False
    try:
        if not conic and source.geom_type == cad.GeomType.LINE:
            expected = _project_edge(source, plane)
            return (isinstance(expected, cad.Edge) and image.geom_type == cad.GeomType.LINE
                    and same_native_planar_curve(expected, image, plane, tolerance=1.e-8))
        if source.geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE):
            return False
        if conic:
            if not qualifies_exact_orthographic(source, plane):
                return False
            expected = exact_orthographic_conic(source, plane)
        else:
            # The normal parallel case is authored without the oblique
            # marker. Never use the generic projector as proof of a fitted
            # oblique result or edge-on shadow.
            adaptor = source.geom_adaptor()
            analytic = adaptor.Circle() if source.geom_type == cad.GeomType.CIRCLE else adaptor.Ellipse()
            normal = cad.Vector(*analytic.Axis().Direction().Coord())
            if normal.cross(plane.z_dir).length > 1.e-8:
                return False
            expected = _project_edge(source, plane)
            if (not isinstance(expected, cad.Edge) or expected.geom_type != source.geom_type
                    or expected.is_closed != source.is_closed):
                return False
        return same_native_planar_curve(expected, image, plane, tolerance=1.e-8)
    except (ValueError, RuntimeError):
        return False


def _exact_projected_vertex(graph, source_id, reference, plane):
    shape = graph.results[source_id]
    names = graph.body_names[source_id]
    body_id = reference["body_id"]
    if names.count(body_id) != 1:
        return None
    try:
        index = _resolve_project_vertex(reference, shape, source_id, names)
        vertex = shape.vertices()[index]
        owner = shape.solids()[names.index(body_id)]
    except (ValueError, IndexError):
        return None
    if sum(vertex.is_same(owned) for owned in owner.vertices()) != 1:
        return None
    local = plane.to_local_coords(vertex.center())
    return plane.from_local_coords((local.X, local.Y, 0.))


def _same_projected_vertex(graph, source_id, reference, plane, point):
    expected = _exact_projected_vertex(graph, source_id, reference, plane)
    return expected is not None and (expected - point).length <= 1.e-8


def _checked_sketch(graph, sketch_id, frame_id, *, allow_points=False):
    if graph.link_issues.get(sketch_id):
        return None
    sketch = graph.results.get(sketch_id)
    frame = graph.results.get(frame_id)
    if (sketch is None or not isinstance(frame, cad.Plane)
            or sketch.plane.location != frame.location
            or (not allow_points and sketch.linked_points) or sketch.spatial_edges):
        return None
    return sketch


def _retained_source(graph, link, step_id, retained, solid_steps):
    source_id = link["source_id"]
    ref = link["reference"]
    if (not isinstance(ref, dict) or not isinstance(source_id, str)
            or source_id not in solid_steps or not graph.feature_precedes(source_id, step_id)
            or ref.get("feature_id") != source_id or ref.get("kind") != link["kind"] or ref.get("version") != 3
            or type(ref.get("body_frame", False)) is not bool
            or not isinstance(ref.get("body_id"), str) or ref["body_id"] not in retained):
        return None
    return source_id, ref


def certify_projected_vertices(graph, sketch, links, frame, retained, solid_steps):
    """Match only strict, live vertex recipes in their model point order."""
    if len(links) != len(frame.linked_points):
        return None
    reviewed = {}
    for link, point in zip(links, frame.linked_points, strict=True):
        if (not isinstance(link, dict) or link.get("kind") != "vertex" or link.get("operation") != "project"
                or set(link) != _PROJECTION_KEYS):
            return None
        identifier = link["id"]
        source = _retained_source(graph, link, sketch.id, retained, solid_steps)
        if not isinstance(identifier, str) or identifier in reviewed or source is None:
            return None
        if not _same_projected_vertex(graph, *source, frame.plane, point):
            return None
        reviewed[identifier] = (identifier, *source)
    return tuple(reviewed.values())


def verify_projected_vertices(graph, candidate, old, new, vertices):
    if len(old.linked_points) != len(vertices) or len(new.linked_points) != len(vertices):
        return False
    return all(
        (before - after).length <= 1.e-8
        and _same_projected_vertex(graph, source_id, ref, old.plane, before)
        and _same_projected_vertex(candidate, source_id, ref, new.plane, after)
        for (_, source_id, ref), before, after in zip(vertices, old.linked_points, new.linked_points, strict=True)
    )


def retained_projection(graph, step, retained, solid_steps, datum_steps):
    """Explicit datum and only live, pinned edges or vertices of retained members."""
    if (step.kind != "planar_sketch" or step.suppressed or step.input_id not in datum_steps
            or set(step.parameters) != {"links", "entities"} or step.parameters["entities"] != []):
        return None
    result = _checked_sketch(graph, step.id, step.input_id, allow_points=True)
    links = step.parameters["links"]
    if result is None or not isinstance(links, list) or not 1 <= len(links) <= 8:
        return None
    live = dict(result.linked_edges)
    if len(live) != len(result.linked_edges):
        return None
    reviewed = {}
    vertices = []
    identities = set()
    for link in links:
        if (not isinstance(link, dict) or link.get("kind") not in ("edge", "vertex")
                or link.get("operation") != "project"):
            return None
        conic = (link["kind"] == "edge" and link.get(EXACT_ORTHOGRAPHIC_CONIC) is True)
        if set(link) != (_PROJECTION_KEYS | {EXACT_ORTHOGRAPHIC_CONIC} if conic else _PROJECTION_KEYS):
            return None
        identifier = link["id"]
        if not isinstance(identifier, str) or identifier in identities:
            return None
        identities.add(identifier)
        kind = link["kind"]
        if kind == "vertex":
            vertices.append(link)
            continue
        source = _retained_source(graph, link, step.id, retained, solid_steps)
        if source is None:
            return None
        source_id, ref = source
        name = f"{identifier}:link"
        edge = live.get(name)
        if name in reviewed or not _proved_edge_projection(graph, source_id, ref, result.plane, edge, conic):
            return None
        reviewed[name] = (name, source_id, ref, conic)
    vertices = certify_projected_vertices(graph, step, vertices, result, retained, solid_steps)
    if reviewed.keys() != live.keys() or vertices is None:
        return None
    return RetainedProjection(step.id, step.input_id, tuple(reviewed.values()), vertices)


def verify_projection(graph, candidate, proof):
    old = _checked_sketch(graph, proof.sketch_id, proof.frame_id, allow_points=bool(proof.vertices))
    new = _checked_sketch(candidate, proof.sketch_id, proof.frame_id, allow_points=bool(proof.vertices))
    if (old is None or new is None or new.plane.location != old.plane.location
            or new.profile_keys != old.profile_keys
            or tuple(name for name, _ in old.linked_edges) != tuple(name for name, _ in new.linked_edges)):
        return False
    originals, replacements = dict(old.linked_edges), dict(new.linked_edges)
    for name, source_id, ref, conic in proof.links:
        edge = replacements[name]
        if (not _proved_edge_projection(candidate, source_id, ref, new.plane, edge, conic)
                or not same_native_planar_curve(originals[name], edge, old.plane, tolerance=1.e-8)):
            return False
    return verify_projected_vertices(graph, candidate, old, new, proof.vertices)

"""Populate a new sketch with verified associative coplanar geometry."""
from itertools import combinations
from math import isfinite
from operator import index as integer_index

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRepBndLib import BRepBndLib
from OCP.Bnd import Bnd_Box
from OCP.Standard import Standard_Failure

from UI.model.component_sketch_scope import read_sketch_scope
from UI.model.geometry_references import resolve_reference
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_projection_curves import projectable_sketch_curves

_MAX_AUTO_FACES = 8
_MAX_AUTO_EDGES = 128
_MAX_VISIBLE_SKETCH_CURVES = 512
_MAX_NEW_SKETCH_LINKS = 64
_PLANE_TOLERANCE = 2.e-7
_CONTACT_TOLERANCE = 1.e-7
_SAME_BOUNDARY_TOLERANCE = 1.e-8
_SKETCH_KINDS = ('planar_sketch', 'spatial_sketch', 'rectangle_sketch')


def project_reference_face_edges(graph, sketch_id, plane_feature):
    reference = plane_feature.parameters.get('face')
    source_id = plane_feature.input_id
    if not isinstance(reference, dict) or source_id is None:
        return False
    shape = graph.results.get(source_id)
    names = graph.body_names.get(source_id)
    if shape is None or not names:
        return False
    try:
        face_index = resolve_reference(reference, shape, source_id, body_names=names)
    except (ValueError, RuntimeError):
        return False
    return _project_faces(graph, sketch_id, plane_feature.id, source_id, (face_index,))


def project_coplanar_face_edges(graph, sketch_id, source_id, displayed_faces):
    """Seed separate coplanar loops from the currently displayed solid faces."""
    feature = graph.feature_step(sketch_id)
    sketch = graph.results.get(sketch_id)
    shape = graph.results.get(source_id)
    names = graph.body_names.get(source_id)
    if (feature is None or feature.kind != 'planar_sketch' or sketch is None or shape is None
            or not names):
        return False
    faces = shape.faces()
    plane = sketch.plane
    if len(faces) > 256:
        return False
    try:
        shown = sorted({integer_index(item) for item in displayed_faces})
    except (ValueError, TypeError):
        return False
    matches = []
    for i in shown:
        if not 0 <= i < len(faces):
            return False
        face = faces[i]
        if (face.geom_type == cad.GeomType.PLANE and abs(face.normal_at().dot(plane.z_dir)) >= 1. - 1.e-10
                and abs(plane.to_local_coords(face.center()).Z) <= 1.e-7):
            matches.append(i)
    if not 1 <= len(matches) <= _MAX_AUTO_FACES:
        return False
    try:
        # Touching or overlapping source faces would create doubled or
        # crossing boundaries. Leave those to explicit Project selection.
        if any(faces[a].distance_to(faces[b]) <= 1.e-7 for a, b in combinations(matches, 2)):
            return False
    except (ValueError, RuntimeError):
        return False
    return _project_faces(graph, sketch_id, feature.input_id, source_id, matches)


def _coplanar_native_edge(edge, plane):
    if not isfinite(edge.length) or edge.length <= 1.e-6:
        return False
    # Certify the full trimmed interval. Endpoints or sampled points cannot
    # establish that a trimmed spline, circle, or ellipse is in the plane.
    box = Bnd_Box()
    local = plane.to_local_coords(edge)
    BRepBndLib.AddOptimal_s(local.wrapped, box, False, False)
    if box.IsVoid() or box.IsOpen():
        return False
    coords = box.Get()
    return all(isfinite(value) for value in coords) and max(abs(coords[2]), abs(coords[5])) <= _PLANE_TOLERANCE


def _open_edge_endpoints(edge):
    if edge.is_closed:
        return ()
    return edge.start_point(), edge.end_point()


def _endpoint_only_contact(left, right):
    """Allow a native sketch chain to meet at its actual shared endpoints."""
    a, b = _open_edge_endpoints(left), _open_edge_endpoints(right)
    if not a or not b:
        return False
    shared = [point for point in a if any((point - other).length <= _CONTACT_TOLERANCE for other in b)]
    if not shared:
        return False
    section = BRepAlgoAPI_Section(left.wrapped, right.wrapped, False)
    section.SetFuzzyValue(_CONTACT_TOLERANCE)
    section.Build()
    if not section.IsDone() or section.Shape().IsNull():
        return False
    result = cad.Compound.cast(section.Shape())
    # If two wires also overlap or cross internally, a common endpoint is
    # insufficient evidence that the combined profile is unambiguous.
    if result.edges() or not (vertices := result.vertices()):
        return False
    points = [vertex.center() for vertex in vertices]
    return (all(any((point - endpoint).length <= _CONTACT_TOLERANCE for endpoint in shared) for point in points)
            and all(any((point - endpoint).length <= _CONTACT_TOLERANCE for point in points) for endpoint in shared))


def _is_same_complete_projected_boundary(left, right):
    if left.geom_type != right.geom_type:
        return False
    tolerance = _SAME_BOUNDARY_TOLERANCE
    if left.geom_type == cad.GeomType.LINE:
        a, b = left.position_at(0.), left.position_at(1.)
        c, d = right.position_at(0.), right.position_at(1.)
        return max((a - c).length, (b - d).length) <= tolerance or max((a - d).length, (b - c).length) <= tolerance
    if (left.geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE)
            or not left.is_closed or not right.is_closed or not left.is_valid or not right.is_valid):
        return False
    if left.geom_type == cad.GeomType.CIRCLE:
        a, b = left.geom_adaptor().Circle(), right.geom_adaptor().Circle()
        radii_a, radii_b = (a.Radius(),), (b.Radius(),)
    else:
        a, b = left.geom_adaptor().Ellipse(), right.geom_adaptor().Ellipse()
        radii_a, radii_b = (a.MajorRadius(), a.MinorRadius()), (b.MajorRadius(), b.MinorRadius())
    if not all(isfinite(radius) and radius > tolerance for radius in (*radii_a, *radii_b)):
        return False
    span = max(*radii_a, *radii_b)
    center_error = a.Location().Distance(b.Location())
    radial_error = max(abs(first - second) for first, second in zip(radii_a, radii_b, strict=True))
    def separation(axis_a, axis_b):
        return span * cad.Vector(axis_a.Direction().Coord()).cross(cad.Vector(axis_b.Direction().Coord())).length

    plane_error = separation(a.Axis(), b.Axis())
    major_error = (separation(a.XAxis(), b.XAxis())
                   if left.geom_type == cad.GeomType.ELLIPSE else 0.)
    return center_error + radial_error + plane_error + major_error <= tolerance


def _valid_curve_layout(witnesses, already_linked):
    for index, (source_id, edge) in enumerate(witnesses):
        # A non-identical contact with an already projected boundary is
        # still ambiguous; only certified complete analytic duplicates were skipped.
        if any(edge.distance_to(old) <= _CONTACT_TOLERANCE for old in already_linked):
            return False
        for other_source, other in witnesses[:index]:
            if (edge.distance_to(other) <= _CONTACT_TOLERANCE
                    and (source_id != other_source or not _endpoint_only_contact(edge, other))):
                return False
    return True


def project_coplanar_sketch_edges(graph, sketch_id, displayed_curves):
    """Project earlier, visible, fully coplanar named sketch curves.

    References are canonical (source step, curve index) taken before entering
    sketch mode. Off-plane and foreign-occurrence curves are ignored. An
    exact full duplicate of an already linked straight or round boundary adds no
    second dependency; other ambiguous contacts refuse new sketch links.
    """
    feature = graph.feature_step(sketch_id)
    sketch = graph.results.get(sketch_id)
    if (feature is None or feature.kind != 'planar_sketch' or sketch is None or feature.parameters.get('entities')
            or feature.parameters.get('points')):
        return False
    old_links = list(feature.parameters.get('links', ()))
    old_edges = tuple(edge for _, edge in sketch.linked_edges)
    old_keys = {key for key, _ in sketch.linked_edges}
    if old_links and (any(link['kind'] not in ('face', 'edge') or link['operation'] != 'project' for link in old_links)
                      or graph.link_issues.get(sketch_id)):
        return False
    target_owner = read_sketch_scope(feature.parameters)
    positions = {}
    for step in graph.features:
        if step.id == sketch_id:
            break
        if step.kind in _SKETCH_KINDS and step.id in graph.results:
            positions[step.id] = (len(positions), step)
    try:
        by_source = {}
        for source_id, index in displayed_curves:
            if source_id not in positions:
                continue
            index = integer_index(index)
            if index < 0:
                return False
            by_source.setdefault(source_id, set()).add(index)
        if sum(map(len, by_source.values())) > _MAX_VISIBLE_SKETCH_CURVES:
            return False
        witnesses, links, keys = [], [], set(old_keys)
        for source_id in sorted(by_source, key=lambda source: positions[source][0]):
            step = positions[source_id][1]
            if read_sketch_scope(step.parameters) != target_owner:
                continue
            source = graph.results[source_id]
            available = projectable_sketch_curves(source)
            for index in sorted(by_source[source_id]):
                if index >= len(available):
                    return False
                _, edge = available[index]
                if not _coplanar_native_edge(edge, sketch.plane):
                    continue
                link, image = make_sketch_link('project', 'sketch_curve', source_id, source, index, (), sketch.plane,
                                               exact_conic=False, exact_spline=False, conic_shadow=False)
                if image.points or len(image.edges) != 1:
                    return False
                key, projected = image.edges[0]
                if any(_is_same_complete_projected_boundary(projected, existing) for existing in old_edges):
                    continue
                if key in keys:
                    return False
                keys.add(key)
                links.append(link)
                witnesses.append((source_id, projected))
                if len(links) > _MAX_NEW_SKETCH_LINKS or len(keys) > _MAX_AUTO_EDGES:
                    return False
        if not links or not _valid_curve_layout(witnesses, old_edges):
            return False
    except (ValueError, RuntimeError, TypeError, Standard_Failure):
        return False
    return _commit_projection(graph, feature, [*old_links, *links], keys)


def _project_faces(graph, sketch_id, plane_id, source_id, face_indices):
    feature = graph.feature_step(sketch_id)
    sketch = graph.results.get(sketch_id)
    if (feature is None or feature.kind != 'planar_sketch' or feature.input_id != plane_id
            or sketch is None or feature.parameters.get('links') or feature.parameters.get('entities')):
        return False
    shape = graph.results.get(source_id)
    names = graph.body_names.get(source_id)
    if shape is None or not names:
        return False
    links, keys = [], set()
    try:
        faces = shape.faces()
        for index in face_indices:
            face = faces[index]
            count = len(face.edges())
            if not 1 <= count <= 64 or len(keys) + count > _MAX_AUTO_EDGES:
                return False
            link, boundary = make_sketch_link('project', 'face', source_id, shape, index, names, sketch.plane)
            names_here = {name for name, _ in boundary.edges}
            if (boundary.points or len(names_here) != count or len(names_here) != len(boundary.edges)
                    or len(link.get('anchors', ())) != count or keys & names_here):
                return False
            links.append(link)
            keys.update(names_here)
    except (ValueError, RuntimeError):
        # Leave sketch creation usable for faces without stable boundaries.
        return False

    return _commit_projection(graph, feature, links, keys)


def _commit_projection(graph, feature, links, keys):
    # Build separately and publish a result only when the entire set
    # replays, so users never get a random subset of projected edges.
    from UI.model.feature_graph import FeatureGraph

    try:
        candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
        candidate.edit(feature.id, parameters={**feature.parameters, 'links': links})
    except (ValueError, RuntimeError, Standard_Failure):
        return False
    rebuilt = candidate.results.get(feature.id)
    if (rebuilt is None or candidate.blocked != graph.blocked or candidate.link_issues != graph.link_issues
            or len(rebuilt.linked_edges) != len(keys) or {name for name, _ in rebuilt.linked_edges} != keys):
        return False
    return candidate

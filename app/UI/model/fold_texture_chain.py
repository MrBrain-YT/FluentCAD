"""Follow an explicit unambiguous chain of native straight folds."""

from dataclasses import dataclass

from UI.model.coplanar_texture_transfer import aligned_coplanar_texture
from UI.model.face_appearance import validate_face_appearances
from UI.model.fold_texture_transfer import _line_segments, matching_fold_edge, unfold_target_texture_chart
from UI.model.planar_appearance_pattern import PlanarPatternFrame
from UI.model.texture_assignments import texture_assignments


MAX_FOLD_TARGETS = 8


@dataclass(frozen=True)
class FoldFace:
    ordinal: int
    token: tuple[str, str]
    chart: PlanarPatternFrame
    edges: tuple


def _visible_fold_face(index, face, hidden):
    key = index.key(face)
    if key is None or index.owners[face] in hidden:
        raise ValueError('Every face in a texture fold chain must be visible and unambiguous.')
    reference = index.resolve_face_reference(*key)
    chart = index.pattern_frame(face)
    if reference is None or not isinstance(chart, PlanarPatternFrame):
        raise ValueError('Only native planar faces can form a texture fold chain.')
    return FoldFace(face, key, chart, tuple(_line_segments(reference[1])))


def _fold_path(face_rows):
    adjacent = {face.ordinal: {} for face in face_rows}
    for i, a in enumerate(face_rows):
        for b in face_rows[i + 1:]:
            hinge = matching_fold_edge(a.edges, b.edges)
            if hinge is not None:
                adjacent[a.ordinal][b.ordinal] = unfold_target_texture_chart(a.chart, b.chart, hinge)
                adjacent[b.ordinal][a.ordinal] = unfold_target_texture_chart(b.chart, a.chart, hinge)
    origin = face_rows[0].ordinal
    if len(adjacent[origin]) != 1 or any(len(edges) > 2 for edges in adjacent.values()):
        raise ValueError('Select one unbranched texture fold chain starting at the source.')
    walk = [origin]
    transitions = []
    while True:
        neighbors = adjacent[walk[-1]]
        onward = [face for face in neighbors if len(walk) < 2 or face != walk[-2]]
        if not onward:
            break
        if len(onward) != 1 or onward[0] in walk:
            raise ValueError('The selected texture folds contain a loop or a branch.')
        transitions.append(neighbors[onward[0]])
        walk.append(onward[0])
    if len(walk) != len(face_rows):
        raise ValueError('Every target must connect to the same texture fold chain.')
    return tuple(walk), tuple(transitions)


def plan_fold_texture_chain(index, entries, source_key, targets, *, hidden_bodies=(), replace_existing=False):
    if type(replace_existing) is not bool:
        raise ValueError('Invalid texture replacement choice.')
    targets = tuple(targets)
    if (not 2 <= len(targets) <= MAX_FOLD_TARGETS or any(type(face) is not int for face in targets)
            or len(set(targets)) != len(targets)):
        raise ValueError('Select from two to eight different target faces for a texture fold chain.')
    records = validate_face_appearances(entries)
    assignments = texture_assignments(index, records)
    source = next((row for row in assignments if row.key == source_key), None)
    if source is None or source.face is None or source.face in targets:
        raise ValueError('Choose a visible source texture that is not a target face.')
    if not replace_existing and {row.face for row in assignments}.intersection(targets):
        raise ValueError('At least one target face already has an image or pattern.')
    hidden = set(hidden_bodies)
    face_rows = tuple(_visible_fold_face(index, face, hidden) for face in (source.face, *targets))
    path, transitions = _fold_path(face_rows)
    charts = {face.ordinal: face.chart for face in face_rows}
    here, recipe = source.face, source.pattern
    planned = []
    for face, unfolded in zip(path[1:], transitions, strict=True):
        recipe = aligned_coplanar_texture(charts[here], unfolded, recipe)
        planned.append((face, recipe))
        here = face
    return records, source.face, tuple(planned)


def prepare_fold_texture_chain(index, entries, source_key, targets, *, hidden_bodies=(), replace_existing=False):
    records, source, planned = plan_fold_texture_chain(
        index, entries, source_key, targets, hidden_bodies=hidden_bodies, replace_existing=replace_existing,
    )
    for face, recipe in planned:
        records = index.edit_pattern(records, (face,), recipe)
    return records, (source, *(face for face, _ in planned))


def fold_route_segments(index, route, hidden_bodies=()):
    """Read the same reviewed hinges for a non-editing viewport highlight."""
    route = tuple(route)
    if (not 3 <= len(route) <= MAX_FOLD_TARGETS + 1 or any(type(face) is not int for face in route)
            or len(set(route)) != len(route)):
        raise ValueError('The reviewed texture route has changed. Review the faces again.')
    hidden = set(hidden_bodies)
    faces = tuple(_visible_fold_face(index, face, hidden) for face in route)
    actual, _ = _fold_path(faces)
    if actual != route:
        raise ValueError('The reviewed texture route has changed. Review the faces again.')
    result = []
    for a, b in zip(faces, faces[1:]):
        edge = matching_fold_edge(a.edges, b.edges)
        if edge is None:  # No inferred extension if native topology changed.
            raise ValueError('The exact faces of the texture fold are no longer available.')
        result.append(tuple(tuple(map(float, point)) for point in edge))
    return tuple(result)

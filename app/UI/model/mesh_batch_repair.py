"""A reviewed, conservative repair pipeline for independent native mesh bodies."""
from collections import defaultdict
from dataclasses import dataclass, replace
from math import isfinite
from uuid import uuid4

import numpy as np

from UI.model.document_mesh import MAX_MESHES, TriangleGeometry, mesh_document
from UI.model.document_mesh_hole_fill import fill_planar_mesh_hole_copy, mesh_boundary_loops
from UI.model.document_mesh_shells import (
    MAX_SHELL_SOURCE_TRIANGLES, _edge_incidence, orient_closed_shells_copy, remove_small_shells_copy,
)
from UI.model.mesh_diagnostics import diagnose_mesh
from UI.model.mesh_repair import clean_mesh_copy


MAX_REVIEW_MESHES = 12
MAX_REVIEW_TRIANGLES = 240_000
_WINDING = frozenset(('none', 'consistent', 'outward'))
_UNORIENTABLE = 'The mesh is not an orientable manifold surface.'


@dataclass(frozen=True)
class RepairRecipe:
    clean: bool = True
    winding: str = 'none'
    end_opening_diameter: float = 0.
    small_shell_percent: float = 0.

    def __post_init__(self):
        if (type(self.clean) is not bool or not isinstance(self.winding, str) or self.winding not in _WINDING
                or type(self.end_opening_diameter) not in (int, float)
                or not isfinite(self.end_opening_diameter) or not 0. <= self.end_opening_diameter <= 1.e6
                or type(self.small_shell_percent) not in (int, float)
                or not isfinite(self.small_shell_percent) or not 0. <= self.small_shell_percent <= 99.
                or 0. < self.small_shell_percent < .001):
            raise ValueError('Choose valid batch mesh repair options.')
        if not (self.clean or self.winding != 'none' or self.end_opening_diameter or self.small_shell_percent):
            raise ValueError('Choose at least one mesh repair operation.')


@dataclass(frozen=True)
class RepairResult:
    source: object
    report_before: object
    report_after: object
    geometry: object = None
    groups: bytes = b''
    cleaned: tuple[int, int, int, int] = (0, 0, 0, 0)
    winding_changes: int = 0
    capped_faces: int = 0
    removed_shell_faces: int = 0
    issue: str | None = None

    @property
    def eligible(self):
        return self.issue is None and self.geometry is not None


def validate_manifold_vertices(faces, stopped):
    neighbors = defaultdict(list)
    for i, (a, b, c) in enumerate(faces.tolist()):
        if i % 1024 == 0 and stopped():
            return False
        neighbors[a].append((b, c))
        neighbors[b].append((a, c))
        neighbors[c].append((a, b))
    for i, links in enumerate(neighbors.values()):
        if i % 1024 == 0 and stopped():
            return False
        incident = defaultdict(list)
        for left, right in links:
            incident[left].append(right)
            incident[right].append(left)
        if any(len(part) not in (1, 2) for part in incident.values()):
            raise ValueError(_UNORIENTABLE)
        if sum(len(part) == 1 for part in incident.values()) not in (0, 2):
            raise ValueError(_UNORIENTABLE)
        visited, pending = set(), [next(iter(incident))]
        while pending:
            vertex = pending.pop()
            if vertex not in visited:
                visited.add(vertex)
                pending.extend(incident[vertex])
        if len(visited) != len(incident):
            raise ValueError(_UNORIENTABLE)
    return True


def consistent_winding(geometry, cancelled=None):
    """Orient an open/closed manifold patch with the fewest flips per component.

    This does not infer outside, inside, volume or cavity nesting. At a tie,
    keep the lowest original face index unchanged. Boundary edges do not
    connect independent patches. A disconnected fan at a vertex is refused.
    """
    stopped = cancelled or (lambda: False)
    if geometry.triangle_count > MAX_SHELL_SOURCE_TRIANGLES:
        raise ValueError('Winding repair supports up to 50,000 triangles per mesh.')
    if stopped():
        return None
    check = diagnose_mesh(geometry)
    if check.duplicate_faces or check.degenerate_faces or check.non_manifold_edges or check.coincident_vertices:
        raise ValueError('Clean invalid vertices, faces, and non-manifold edges before repairing winding.')
    faces = geometry.faces
    if not validate_manifold_vertices(faces, stopped):
        return None
    order, reversed_edge, starts, counts = _edge_incidence(geometry)
    pairs = starts[counts == 2]
    first, second = order[pairs], order[pairs + 1]
    requirements = reversed_edge[first] == reversed_edge[second]
    adjacent = [[] for _ in faces]
    for a, b, reverse in zip(first // 3, second // 3, requirements, strict=True):
        adjacent[a].append((b, int(reverse)))
        adjacent[b].append((a, int(reverse)))
    assigned = np.full(len(faces), -1, dtype=np.int8)
    visited = 0
    for start in range(len(faces)):
        if assigned[start] != -1:
            continue
        assigned[start] = 0
        batch, queue = [], [start]
        while queue:
            face = queue.pop()
            batch.append(face)
            visited += 1
            if visited % 512 == 0 and stopped():
                return None
            for other, flips in adjacent[face]:
                expected = assigned[face] ^ flips
                if assigned[other] == -1:
                    assigned[other] = expected
                    queue.append(other)
                elif assigned[other] != expected:
                    raise ValueError(_UNORIENTABLE)
        ids = np.asarray(batch)
        if np.count_nonzero(assigned[ids]) * 2 > len(ids):
            assigned[ids] ^= 1
    if stopped():
        return None
    count = int(assigned.sum())
    if not count:
        return geometry, 0
    edited = faces.copy()
    selected = assigned == 1
    edited[selected] = faces[selected][:, (0, 2, 1)]
    output = TriangleGeometry(geometry.coordinates, edited.astype('<u4', copy=False).tobytes())
    after = diagnose_mesh(output)
    if after.inconsistent_edges or after.boundary_edges != check.boundary_edges or after.non_manifold_edges:
        raise ValueError(_UNORIENTABLE)
    return output, count


def _maximum_rim_distance(points, stopped):
    best = 0.
    # Bounded by mesh_boundary_loops() to 2,048 vertices. Work in a
    # shifted chart and compare the true pairwise diameter (not its AABB).
    cloud = points - points[0]
    for start in range(0, len(cloud), 128):
        if stopped():
            return None
        delta = cloud[start:start + 128, None] - cloud[None, :]
        squares = np.einsum('ijk,ijk->ij', delta, delta)
        best = max(best, float(squares.max()))
    return best ** .5


def _fill_single_end(source, maximum, stopped):
    diagnostics = diagnose_mesh(source.geometry)
    if not diagnostics.boundary_edges:
        return source.geometry, source.face_groups, 0
    loops = mesh_boundary_loops(source.geometry)
    if len(loops) != 1:
        raise ValueError('Automatic end capping requires exactly one boundary loop.')
    rim, = loops
    diameter = _maximum_rim_distance(source.geometry.points[list(rim)], stopped)
    if diameter is None:
        return None
    if diameter > maximum + 1.e-9:
        raise ValueError('The open rim is larger than the reviewed cap limit.')
    filled = fill_planar_mesh_hole_copy(source, rim, cancelled=stopped)
    if filled is None:
        return None
    mesh, groups = filled
    return mesh, groups, mesh.triangle_count - source.geometry.triangle_count


def _orient_outward(source, stopped):
    # The closed-shell tool rejects nonmanifold solids and overlapping shell
    # bounds; do not guess whether nested closed surfaces are exterior skins.
    if not validate_manifold_vertices(source.geometry.faces, stopped):
        return None
    oriented = orient_closed_shells_copy(source, cancelled=stopped, allow_unchanged=True)
    return oriented[0] if oriented is not None else None


def _review_one(source, recipe, stopped):
    clean_counts = (0, 0, 0, 0)
    oriented = capped = islands = 0
    before = diagnose_mesh(source.geometry)
    candidate = source
    try:
        if recipe.clean:
            cleanup = clean_mesh_copy(candidate.geometry, face_groups=candidate.face_groups)
            if stopped():
                return None
            if cleanup.geometry is None:
                raise ValueError('Cleanup would leave no triangles. The source was not changed.')
            candidate = replace(candidate, geometry=cleanup.geometry, face_groups=cleanup.face_groups)
            clean_counts = (cleanup.welded_vertices, cleanup.degenerate_triangles, cleanup.duplicate_triangles,
                            cleanup.unused_vertices)
        if recipe.small_shell_percent:
            result = remove_small_shells_copy(candidate, recipe.small_shell_percent, cancelled=stopped,
                                              allow_unchanged=True)
            if result is None:
                return None
            mesh, groups, _ = result
            islands = candidate.geometry.triangle_count - mesh.triangle_count
            candidate = replace(candidate, geometry=mesh, face_groups=groups)
        winding_baseline = candidate.geometry.faces
        if recipe.winding == 'consistent' or (recipe.winding == 'outward' and recipe.end_opening_diameter):
            result = consistent_winding(candidate.geometry, stopped)
            if result is None:
                return None
            mesh, _ = result
            candidate = replace(candidate, geometry=mesh)
        if recipe.end_opening_diameter:
            result = _fill_single_end(candidate, recipe.end_opening_diameter, stopped)
            if result is None:
                return None
            mesh, labels, capped = result
            candidate = replace(candidate, geometry=mesh, face_groups=labels)
        if recipe.winding == 'outward':
            mesh = _orient_outward(candidate, stopped)
            if mesh is None:
                return None
            candidate = replace(candidate, geometry=mesh)
        if recipe.winding != 'none':
            authored_faces = candidate.geometry.faces[:len(winding_baseline)]
            oriented = int(np.count_nonzero(np.any(authored_faces != winding_baseline, axis=1)))
        if stopped():
            return None
        after = diagnose_mesh(candidate.geometry)
        if (after.non_manifold_edges > before.non_manifold_edges
                or after.inconsistent_edges > before.inconsistent_edges):
            raise ValueError('The selected repair would add mesh edge conflicts.')
    except ValueError as exc:
        return RepairResult(source, before, None, issue=str(exc))
    changed = (candidate.geometry != source.geometry or candidate.face_groups != source.face_groups)
    # The UI separately reports "no changes" instead of making a copy of the input.
    return RepairResult(source, before, after, candidate.geometry if changed else None, candidate.face_groups,
                        clean_counts, oriented, capped, islands)


def review_mesh_repairs(meshes, recipe, *, cancelled=None):
    if not isinstance(recipe, RepairRecipe):
        raise ValueError('Choose valid batch mesh repair options.')
    sources = mesh_document(meshes)
    if (not 1 <= len(sources) <= MAX_REVIEW_MESHES
            or sum(source.geometry.triangle_count for source in sources) > MAX_REVIEW_TRIANGLES):
        raise ValueError('Review up to 12 mesh bodies and 240,000 triangles at a time.')
    stopped = cancelled or (lambda: False)
    output = []
    for source in sources:
        if stopped() or (review := _review_one(source, recipe, stopped)) is None:
            return None
        output.append(review)
    return tuple(output)


def plan_repaired_copies(document, reviewed, selected_ids, *, suffix, visible=False):
    """Publish only explicitly selected, unchanged-source reports as one batch."""
    meshes = mesh_document(document)
    available = {mesh.identity: mesh for mesh in meshes}
    if (not isinstance(suffix, str) or not suffix.strip() or len(suffix) > 50
            or not suffix.isprintable() or type(visible) is not bool
            or not isinstance(selected_ids, (list, tuple, set, frozenset))
            or not all(isinstance(item, str) for item in selected_ids)):
        raise ValueError('Choose valid repaired mesh copy options.')
    selected = frozenset(selected_ids)
    reviews = tuple(reviewed)
    if not all(isinstance(result, RepairResult) for result in reviews):
        raise ValueError('Choose valid repaired mesh copy options.')
    by_id = {result.source.identity: result for result in reviews}
    if (not selected or not selected <= by_id.keys() or len(by_id) != len(reviews)
            or any(not by_id[key].eligible or available.get(key) is not by_id[key].source for key in selected)):
        raise ValueError('The reviewed mesh collection changed. Review it again.')
    if len(meshes) + len(selected) > MAX_MESHES:
        raise ValueError('The document mesh limit has been reached.')
    used = {mesh.name.casefold() for mesh in meshes}
    added = []
    for report in reviews:
        source = report.source
        if source.identity not in selected:
            continue
        base = f' · {suffix}'
        for i in range(1, MAX_MESHES + 2):
            ending = base if i == 1 else f'{base} {i}'
            name = source.name[:120 - len(ending)].rstrip() + ending
            if name.casefold() not in used:
                break
        used.add(name.casefold())
        added.append(replace(source, identity=uuid4().hex, name=name, geometry=report.geometry,
                             visible=visible, face_groups=report.groups))
    return mesh_document((*meshes, *added))

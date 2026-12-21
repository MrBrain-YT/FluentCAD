"""Convert one truly planar mesh face group into independent CAD sketch loops."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np

from UI.model.document_mesh_section import _section_paths
from UI.model.mesh_group_inspection import INTERFACE, NONMANIFOLD, OPEN, WINDING


MAX_INPUT_EDGES = 2048
MAX_PROFILE_EDGES = 128


@dataclass(frozen=True, slots=True)
class GroupProfile:
    origin: tuple
    x_dir: tuple
    normal: tuple
    loops: tuple
    material_area: float
    regions: tuple

    def features(self, sketch_name, plane_name):
        """Use named shared points so ordinary Sketch editing keeps corners joined."""
        from UI.model.feature_graph import Feature

        points, entities = {}, []
        for loop_id, loop in enumerate(self.loops):
            names = []
            for vertex, xy in enumerate(loop[:-1]):
                name = f'loop_{loop_id}_vertex_{vertex}'
                names.append(name)
                points[name] = list(xy)
            for left, right in zip(names, names[1:] + names[:1], strict=True):
                entities.append({'type': 'line', 'points': [left, right]})
        plane = Feature.create(plane_name[:128], 'datum_plane',
                               {'origin': list(self.origin), 'x_dir': list(self.x_dir), 'normal': list(self.normal)})
        return plane, Feature.create(sketch_name[:128], 'planar_sketch', {'points': points, 'entities': entities},
                                     plane.id)


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _loops_touch(loops, epsilon):
    """Reject crossings, contacts, overlaps and adjacent edges that backtrack."""
    edges = []
    for i, loop in enumerate(loops):
        count = len(loop) - 1
        for j in range(count):
            edges.append((i, j, count, loop[j], loop[j + 1]))
            a, b, c = loop[j - 1 if j else count - 1], loop[j], loop[j + 1]
            ab, cb = a - b, c - b
            if np.dot(ab, cb) > 0 and abs(_cross(ab, cb)) <= epsilon * max(np.linalg.norm(ab), np.linalg.norm(cb)):
                return True
    for k, (i, j, count, a, b) in enumerate(edges):
        ab = b - a
        e1 = epsilon * np.linalg.norm(ab)
        for q in range(k + 1, len(edges)):
            other, segment, _, c, d = edges[q]
            if i == other and (segment - j) in (1, count - 1):
                continue
            if (np.any(np.maximum(a, b) + epsilon < np.minimum(c, d))
                    or np.any(np.maximum(c, d) + epsilon < np.minimum(a, b))):
                continue
            cd = d - c
            e2 = epsilon * np.linalg.norm(cd)
            ac, ad, ca, cb = _cross(ab, c - a), _cross(ab, d - a), _cross(cd, a - c), _cross(cd, b - c)
            if (min(ac, ad) <= e1 and max(ac, ad) >= -e1
                    and min(ca, cb) <= e2 and max(ca, cb) >= -e2):
                return True
    return False


def _contains(loop, point):
    x, y = point
    inside = False
    for (a, b), (c, d) in zip(loop[:-1], loop[1:], strict=True):
        if (b > y) != (d > y) and x < a + (c - a) * (y - b) / (d - b):
            inside = not inside
    return inside


def planar_group_profile(mesh, report, group):
    """Use native coordinates with submicron noise allowance, never fit curved groups.

    All selected triangles lie on one plane and agree on orientation. Outline
    edges must form disjoint closed indexed loops. A second validation rejects
    2D intersections and inconsistent filled area, including overlapping islands.
    """
    outline = report.outline(group)
    if outline is None or len(outline[0]) > MAX_INPUT_EDGES:
        raise ValueError('The face group has too many edges for a sketch.')
    edges, flags = outline
    if (flags & (NONMANIFOLD | WINDING)).any():
        raise ValueError('Repair the flagged edges before creating a group sketch.')
    rim = edges[(flags & (OPEN | INTERFACE)) != 0]
    if len(rim) < 3:
        raise ValueError('Choose a face group with closed planar boundaries.')
    neighbors = defaultdict(int)
    for left, right in rim:
        neighbors[int(left)] += 1
        neighbors[int(right)] += 1
    if any(degree != 2 for degree in neighbors.values()):
        raise ValueError('The group boundaries touch or branch at a vertex.')

    points = mesh.geometry.points
    polygons = points[mesh.geometry.faces[mesh.group_labels == group]]
    doubles = np.cross(polygons[:, 1] - polygons[:, 0], polygons[:, 2] - polygons[:, 0])
    sizes = np.linalg.norm(doubles, axis=1)
    first = int(np.argmax(sizes))
    if sizes[first] <= 1e-16:
        raise ValueError('The face group has no usable planar area.')
    origin = polygons[first, 0]
    normal = doubles[first] / sizes[first]
    world_span = float(np.abs(polygons).max())
    epsilon = max(1.e-7, 32 * np.spacing(max(1., world_span)))
    if np.max(np.abs((polygons - origin) @ normal)) > epsilon:
        raise ValueError('Choose a planar face group. A curved group is not projected into a sketch.')
    if np.any(doubles @ normal <= epsilon**2):
        raise ValueError('The face group contains flat or reversed triangles.')

    edges_world = points[rim]
    portions = edges_world[:, 1] - edges_world[:, 0]
    lengths = np.linalg.norm(portions, axis=1)
    if (lengths <= epsilon).any():
        raise ValueError('A group boundary edge is shorter than the geometric tolerance.')
    tangent = portions[int(np.argmax(lengths))]
    # Remove roundoff in the normal direction without changing planar geometry.
    axis = tangent - np.dot(tangent, normal) * normal
    axis /= np.linalg.norm(axis)
    basis = np.asarray((axis, np.cross(normal, axis))).T
    # Joining uses mesh indices above. Detect coincident distinct vertices before
    # handing the projected coordinates to the shared contour stitcher.
    boundary = np.array(sorted(neighbors))
    xy = (points[boundary] - origin) @ basis
    if len(np.unique(xy, axis=0)) != len(boundary):
        raise ValueError('Separate coincident group boundaries before creating a sketch.')
    local = xy[np.searchsorted(boundary, rim)]
    loops = _section_paths(local, epsilon * .25)
    if sum(len(loop) - 1 for loop in loops) > MAX_PROFILE_EDGES:
        raise ValueError('The group sketch exceeds 128 straight segments.')
    if any(len(loop) < 4 or not np.array_equal(loop[0], loop[-1]) for loop in loops):
        raise ValueError('Choose a face group with closed planar boundaries.')
    if _loops_touch(loops, epsilon):
        raise ValueError('The projected group boundaries overlap or touch.')
    areas = [abs(sum(_cross(p, q) for p, q in zip(loop[:-1], loop[1:], strict=True))) * .5 for loop in loops]
    if min(areas) <= epsilon**2:
        raise ValueError('A group boundary encloses no usable planar area.')
    surrounding = [tuple(j for j, other in enumerate(loops) if i != j and _contains(other, loop[0]))
                   for i, loop in enumerate(loops)]
    material = sum(area * (-1 if len(parents) % 2 else 1)
                   for area, parents in zip(areas, surrounding, strict=True))
    region_areas = list(areas)
    for i, containers in enumerate(surrounding):
        if containers:
            parent = min(containers, key=areas.__getitem__)
            region_areas[parent] -= areas[i]
    triangle_area = float(sizes.sum()) * .5
    if abs(material - triangle_area) > max(epsilon * float(lengths.sum()) * 2, triangle_area * 1.e-10):
        raise ValueError('The group boundaries do not enclose the same area as its triangles.')
    return GroupProfile(tuple(map(float, origin)), tuple(map(float, axis)), tuple(map(float, normal)),
                        tuple(tuple(tuple(map(float, xy)) for xy in loop) for loop in loops), float(material), tuple(sorted(region_areas)))


def prepare_planar_group_sketch(graph, mesh, report, group, sketch_name, plane_name):
    """Build and check all resulting profile regions before mutating the document."""
    from UI.model.feature_graph import FeatureGraph

    expected = planar_group_profile(mesh, report, group)
    datum, sketch = expected.features(sketch_name, plane_name)
    baseline = graph if graph is not None else FeatureGraph()
    candidate = baseline.inserting(len(baseline.features), [datum, sketch])
    result = candidate.results.get(sketch.id)
    if result is None or candidate.latest_solid is not baseline.latest_solid:
        raise ValueError('Creating the group sketch would change the existing solid.')
    actual = sorted(face.area for face in result.profiles)
    if len(actual) != len(expected.regions) or not np.allclose(actual, expected.regions, rtol=1e-9, atol=1e-8):
        raise ValueError('The group could not be reproduced as editable CAD sketch regions.')
    return candidate, sketch.id, baseline if graph is None else None

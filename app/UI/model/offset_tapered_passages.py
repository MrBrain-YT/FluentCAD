"""Offset a uniform stock's planar caps while retaining exact turned passages."""
from collections import defaultdict
from itertools import combinations
import math

import build123d as cad

from UI.model.heal_blind_pockets import MAX_REVIEW_FACES, _incidence, _volume, _volume_of_common
from UI.model.heal_native_through import close_reviewed_passages, review_native_through_passages
from UI.model.prismatic_face_offset import _area_and_topology, offset_prismatic_caps
from UI.model.stepped_round_offsets import offset_stepped_round_stock


TAPERED_PASSAGE_OFFSET = 'preserve_tapered_passages'
TAPERED_PASSAGE_OFFSET_ARCHIVE = 434
TAPERED_PASSAGE_WALL_OFFSET = 'preserve_tapered_passages_with_walls'
TAPERED_PASSAGE_WALL_OFFSET_ARCHIVE = 436
TAPERED_PASSAGE_WALL_REPLACEMENT = 'replace_tapered_passage_walls'
TAPERED_PASSAGE_WALL_REPLACEMENT_ARCHIVE = 437
TAPERED_PASSAGE_STOCK_MOVE = 'move_stock_preserving_tapered_passages'
TAPERED_PASSAGE_STOCK_MOVE_ARCHIVE = 438
TAPERED_PASSAGE_REPLACEMENT = 'replace_tapered_passage_caps'
TAPERED_PASSAGE_REPLACEMENT_ARCHIVE = 435
_REL = 5.e-8
_WALLS = (cad.GeomType.CYLINDER, cad.GeomType.CONE, cad.GeomType.PLANE)


def _same_plane(first, second, tolerance):
    if (first.geom_type != cad.GeomType.PLANE or second.geom_type != cad.GeomType.PLANE
            or first.normal_at().dot(second.normal_at()) < 1. - 1.e-9):
        return False
    return abs((first.center() - second.center()).dot(first.normal_at())) <= tolerance


def _find_caps(body, moves, tolerance):
    if not 1 <= len(moves) <= 2 or any(face.geom_type != cad.GeomType.PLANE for face, _ in moves):
        raise ValueError('Select one or both opposed planar caps of the pierced stock.')
    top = moves[0][0]
    outward = top.normal_at()
    outer = cad.Face(top.outer_wire())
    partners = []
    for face in body.faces():
        if face.geom_type != cad.GeomType.PLANE or outward.dot(face.normal_at()) > -1. + 1.e-9:
            continue
        length = (top.center() - face.center()).dot(outward)
        if length > tolerance and _area_and_topology(
                cad.Face(face.outer_wire()).moved(cad.Location(outward * length)), outer, tolerance):
            partners.append(face)
    if len(partners) != 1 or len(moves) == 2 and not moves[1][0].is_same(partners[0]):
        raise ValueError('Could not identify two opposed stock caps with the same outer footprint.')
    return top, partners[0]


def _passage_walls(body, caps):
    faces = tuple(body.faces())
    endpoint = {i for i, face in enumerate(faces) if any(face.is_same(cap) for cap in caps)}
    owners = _incidence(faces)
    adjacent = defaultdict(set)
    for indices in owners.values():
        for i in indices - endpoint:
            adjacent[i].update(indices - endpoint - {i})
    seeds = set()
    for cap in caps:
        for rim in cap.inner_wires():
            owners_at = set().union(*(owners[edge] - endpoint for edge in rim.edges()))
            if not owners_at:
                raise ValueError('A reviewed cap hole does not have a complete passage wall.')
            seeds.update(owners_at)
    if not seeds:
        raise ValueError('The selected stock has no reviewed through passages.')
    done, todo = set(), list(seeds)
    while todo:
        i = todo.pop()
        if i in done:
            continue
        done.add(i)
        if len(done) > MAX_REVIEW_FACES or faces[i].geom_type not in _WALLS:
            raise ValueError('Select stock with bounded native cylindrical or conical passages.')
        todo.extend(adjacent[i] - done)
    return tuple(faces[i] for i in sorted(done))


def _remap_caps(filled, caps, tolerance):
    result = []
    for cap in caps:
        outer = cad.Face(cap.outer_wire())
        matches = [f for f in filled.faces() if _same_plane(cap, f, tolerance) and not f.inner_wires()
                   and _area_and_topology(outer, f, tolerance)]
        if len(matches) != 1:
            raise ValueError('The restored stock cap no longer has the reviewed original footprint.')
        result.append(matches[0])
    return tuple(result)


def _adjust_plugs(review, targets, distances, tolerance):
    result = []
    for passage in review.passages:
        jobs = []
        sides = set()
        for mouth in passage.mouths:
            cap = review.faces[mouth.face]
            matching = [i for i, target in enumerate(targets) if _same_plane(cap, target, tolerance)
                        and _area_and_topology(cad.Face(cap.outer_wire()), cad.Face(target.outer_wire()), tolerance)]
            if len(matching) != 1 or matching[0] in sides:
                raise ValueError('Each preserved tapered passage must open on the two opposed stock caps only.')
            index = matching[0]
            sides.add(index)
            patch = cad.Face(cap.inner_wires()[mouth.slot])
            plugs = [f for f in passage.plug.faces() if _same_plane(cap, f, tolerance)
                     and _area_and_topology(f, patch, tolerance)]
            if len(plugs) != 1:
                raise ValueError('Could not identify the exact planar ends of a turned passage.')
            if distances[index] != 0.:
                jobs.append((plugs[0], distances[index]))
        if sides != {0, 1}:
            raise ValueError('Each preserved tapered passage must run from one stock cap to the other.')
        result.append(offset_stepped_round_stock(passage.plug, jobs) if jobs else passage.plug)
    return tuple(result)


def offset_caps_with_tapered_passages(body, moves, *, walls=False, side_supports=None):
    """Prove complete voids, move the outer caps, then cut only the updated voids."""
    if not isinstance(body, cad.Solid) or not body.is_valid or len(body.faces()) > 256:
        raise ValueError('Choose valid prismatic stock with at most 256 native faces.')
    tolerance = max(4.e-7, 2.e-9 * body.bounding_box().size.length)
    if walls:
        pierced = tuple(face for face in body.faces() if face.geom_type == cad.GeomType.PLANE and face.inner_wires())
        if len(pierced) != 2:
            raise ValueError('Select stock with two unique pierced planar end caps.')
        caps = _find_caps(body, [(cap, 0.) for cap in pierced], tolerance)
        if not moves or any(face.geom_type != cad.GeomType.PLANE for face, _ in moves):
            raise ValueError('Select planar exterior walls and optional end caps.')
        side_moves = tuple((face, d) for face, d in moves if not any(face.is_same(cap) for cap in caps))
        if not side_moves:
            raise ValueError('Select at least one exterior side wall for this tapered-passage offset.')
    else:
        caps = _find_caps(body, moves, tolerance)
        side_moves = ()
    side_supports = side_supports or {}
    if set(side_supports) - {face for face, _ in side_moves} or any(not isinstance(tool, cad.Plane)
                                                                  for tool in side_supports.values()):
        raise ValueError('Each rotated exterior support needs one reviewed side wall.')
    if len({face for face, _ in moves}) != len(moves):
        raise ValueError('Each moved stock support must be selected only once.')
    distances = tuple(next((d for face, d in moves if face.is_same(cap)), 0.) for cap in caps)
    review = review_native_through_passages(body, _passage_walls(body, caps))
    filled = close_reviewed_passages(review)
    filled_caps = _remap_caps(filled, caps, tolerance)
    if side_moves:
        from UI.model.prismatic_side_walls import WallTarget, replace_prismatic_side_walls

        side_tasks = []
        for face, distance in side_moves:
            original = [f for f in filled.faces() if _same_plane(f, face, tolerance)
                        and _area_and_topology(f, face, tolerance)]
            if len(original) != 1:
                raise ValueError('A selected offset wall is not one complete original exterior support.')
            support, = original
            normal = support.normal_at()
            target = side_supports.get(face)
            if target is None:
                target = cad.Plane(origin=support.center() + normal * distance, z_dir=normal)
            side_tasks.append(WallTarget(support, target))
        filled = replace_prismatic_side_walls(filled, side_tasks, cap_witnesses=filled_caps)
        filled_caps = _caps_on_planes(filled, filled_caps, tolerance)
    blank = offset_prismatic_caps(filled, tuple(zip(filled_caps, distances, strict=True))) if any(distances) else filled
    review_caps = tuple(cap.moved(cad.Location(cap.normal_at() * delta))
                        for cap, delta in zip(filled_caps, distances, strict=True))
    lateral = [face for face in blank.faces() if not any(_same_plane(face, cap, tolerance) for cap in review_caps)]
    plugs = _adjust_plugs(review, caps, distances, tolerance)
    for plug in plugs:
        if not math.isclose(_volume_of_common(blank, plug, curved=True), _volume(plug), rel_tol=_REL, abs_tol=1.e-7):
            raise ValueError('The adjusted passage would escape the original side walls.')
        if walls and any(face.distance_to(plug) <= tolerance for face in lateral):
            raise ValueError('An offset side wall would touch a preserved passage.')
    if any(first.distance_to(last) <= tolerance for first, last in combinations(plugs, 2)):
        raise ValueError('The adjusted passages would touch or overlap under the caps.')
    pieces = tuple(blank.cut(*plugs).solids())
    expected = _volume(blank) - sum(map(_volume, plugs))
    if (len(pieces) != 1 or not pieces[0].is_valid or len(pieces[0].faces()) != len(body.faces())
            or not math.isclose(_volume(pieces[0]), expected, rel_tol=_REL, abs_tol=1.e-7)):
        raise ValueError('Cap offsets did not retain the exact reviewed passages and stock walls.')
    result, = pieces
    for target in review_caps:
        matches = [face for face in result.faces() if _same_plane(face, target, tolerance)
                   and _area_and_topology(cad.Face(face.outer_wire()), cad.Face(target.outer_wire()), tolerance)
                   and len(face.inner_wires()) == len(plugs)]
        if len(matches) != 1:
            raise ValueError('The resulting cap does not retain every reviewed passage opening.')
    return result

def _caps_on_planes(body, original_caps, tolerance):
    reviewed = []
    for cap in original_caps:
        hits = [f for f in body.faces() if _same_plane(f, cap, tolerance)]
        if len(hits) != 1:
            raise ValueError('The revised stock has no unique face on the original end plane.')
        reviewed.append(hits[0])
    return tuple(reviewed)


def replace_caps_with_tapered_passages(body, replacements, *, walls=False):
    """Use reviewed parallel target supports without changing original bore axes."""
    from UI.model.prismatic_face_offset import _whole_face_area

    if not 1 <= len(replacements) <= (16 if walls else 2):
        raise ValueError('Choose complete tapered-passage caps or reviewed exterior walls.')
    moves, requirements, side_supports = [], [], {}
    for face, tool, extend in replacements:
        if (face.geom_type != cad.GeomType.PLANE or type(extend) is not bool
                or not isinstance(tool, (cad.Plane, cad.Face))
                or isinstance(tool, cad.Face) and tool.geom_type != cad.GeomType.PLANE):
            raise ValueError('Tapered-cap replacement requires a parallel planar target.')
        plane = tool if isinstance(tool, cad.Plane) else cad.Plane(tool)
        n = face.normal_at().normalized()
        side = walls and not face.inner_wires()
        if side:
            # The exact prismatic wall proof checks that the plane still
            # contains the extrusion direction and that corners don't reverse.
            side_supports[face] = plane
            moves.append((face, 0.))
        else:
            if n.cross(plane.z_dir).length > 1.e-9:
                raise ValueError('Tapered-cap replacement requires a parallel planar target.')
            distance = (plane.origin - face.center()).dot(n)
            if not math.isfinite(distance) or not 1.e-6 < abs(distance) <= 1.e6:
                raise ValueError('The replacement must move the reviewed cap by a nonzero bounded distance.')
            moves.append((face, distance))
        if isinstance(tool, cad.Face) and not extend:
            # Use the final face on the exact tool plane, since its area and
            # perimeter can change when a neighboring wall was also edited.
            requirements.append((plane, tool))
    result = offset_caps_with_tapered_passages(body, moves, walls=walls, side_supports=side_supports)
    tolerance = max(4.e-7, 2.e-9 * body.bounding_box().size.length)
    for plane, tool in requirements:
        actual = [face for face in result.faces() if face.geom_type == cad.GeomType.PLANE
                  and face.normal_at().cross(plane.z_dir).length <= 1.e-9
                  and abs((face.center() - plane.origin).dot(plane.z_dir)) <= tolerance]
        if len(actual) != 1 or not _whole_face_area(actual[0], tool, tolerance):
            raise ValueError('The finite replacement face does not cover the new cap material.')
    return result

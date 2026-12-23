"""Simultaneous native radius changes of separate cylindrical through bores."""
from dataclasses import replace
from itertools import combinations
import math

import build123d as cad

from UI.model.heal_blind_pockets import _volume, _volume_of_common
from UI.model.heal_native_through import close_reviewed_passages, review_native_through_passages
from UI.model.offset_round_stock import _prove_round_stock, _radial_sense, _same
from UI.model.offset_tapered_passages import _adjust_plugs, _find_caps, _passage_walls, _remap_caps, _same_plane
from UI.model.prismatic_face_offset import _area_and_topology, offset_prismatic_caps
from UI.model.round_surface_support import round_band, support_of


CYLINDRICAL_PASSAGE_OFFSET = 'cylindrical_passage_wall_offset'
CYLINDRICAL_PASSAGE_OFFSET_ARCHIVE = 543
CYLINDRICAL_BORE_CAP_OFFSET = 'cylindrical_bore_and_cap_offset'
CYLINDRICAL_BORE_CAP_OFFSET_ARCHIVE = 544
_MOUTH_ERROR = 'Select one complete cylindrical bore open on both opposed planar caps.'
_CLEARANCE_ERROR = 'An adjusted bore would touch another passage or break through the exterior.'


def _same_bore(first, second, tolerance):
    if (first.axis.cross(second.axis).length > 1.e-9
            or (first.center-second.center).cross(first.axis).length > tolerance
            or not _same(first.base_radius,second.base_radius,tolerance)):
        return False
    mapped = sorted(first.station(second.point(end)) for end in (second.start,second.end))
    return _same(first.start,mapped[0],tolerance) and _same(first.end,mapped[1],tolerance)


def _proved_bore(review, passage):
    if len(passage.faces) != 1 or len(passage.mouths) != 2:
        raise ValueError(_MOUTH_ERROR)
    face = review.faces[next(iter(passage.faces))]
    caps = tuple(review.faces[mouth.face] for mouth in passage.mouths)
    if caps[0].normal_at().dot(caps[1].normal_at()) > -1. + 1.e-9:
        raise ValueError(_MOUTH_ERROR)
    wall, plug_support, inner_wall, _, _, tolerance = _prove_round_stock(passage.plug)
    original_support = support_of(face)
    if (wall.geom_type != cad.GeomType.CYLINDER or inner_wall is not None
            or _radial_sense(face,original_support) > 0
            or not original_support.full_wrap(face)
            or not _same_bore(original_support,plug_support,max(tolerance,review.tolerance))):
        raise ValueError(_MOUTH_ERROR)
    return plug_support, caps


def _has_bore(result, wanted, tolerance):
    matches = []
    for face in result.faces():
        if face.geom_type != cad.GeomType.CYLINDER:
            continue
        support = support_of(face)
        if (_same_bore(wanted,support,tolerance) and support.full_wrap(face)
                and _radial_sense(face,support) < 0):
            matches.append(face)
    return len(matches) == 1


def offset_cylindrical_passages(body, moves):
    """Resize proved native voids without moving other walls or cap planes."""
    if not moves or any(face.geom_type != cad.GeomType.CYLINDER for face,_ in moves):
        raise ValueError(_MOUTH_ERROR)
    review = review_native_through_passages(body,[face for face,_ in moves])
    distances = dict(zip(review.pick_indices,(value for _,value in moves),strict=True))
    tolerance = review.tolerance
    descriptions = [_proved_bore(review,passage) for passage in review.passages]
    cap_witnesses = descriptions[0][1]
    if any(not all(any(cap.is_same(reference) for reference in cap_witnesses) for cap in caps)
           for _,caps in descriptions):
        raise ValueError('All adjusted bores in one body must share the same two stock caps.')
    blank = close_reviewed_passages(review)
    supports = tuple(_shift_radius(support, distances[next(iter(passage.faces))], tolerance)
                     for passage,(support,_) in zip(review.passages,descriptions,strict=True))
    plugs = tuple(round_band(support,support.start,support.end) for support in supports)
    return _cut_reviewed_bores(body,blank,plugs,supports,cap_witnesses,cap_witnesses,tolerance)


def _shift_radius(support, distance, tolerance):
    # The outward direction of the material points into a bore.
    radius = support.base_radius-distance
    if not math.isfinite(radius) or radius <= tolerance:
        raise ValueError('The normal offset would close the selected cylindrical bore.')
    return replace(support,base_radius=radius)


def _shift_bore(support, original_caps, moved_caps, tolerance):
    ends = sorted((support.station(cap.center()), i) for i,cap in enumerate(original_caps))
    if (not _same(support.start,ends[0][0],tolerance) or not _same(support.end,ends[1][0],tolerance)
            or any(abs(support.axis.dot(cap.normal_at())) < 1.-1.e-9 for cap in original_caps)):
        raise ValueError(_MOUTH_ERROR)
    low,high = (support.station(moved_caps[i].center()) for _,i in ends)
    if high-low <= tolerance:
        raise ValueError('The two offset cap planes would cross or collapse.')
    return replace(support,start=low,end=high)


def offset_cylindrical_bores_and_caps(body, moves):
    """Resize selected bores and move opposed stock ends in one reviewed cut."""
    cap_moves = [(face,delta) for face,delta in moves if face.geom_type==cad.GeomType.PLANE]
    radial = [(face,delta) for face,delta in moves if face.geom_type==cad.GeomType.CYLINDER]
    if not cap_moves or not radial or len(cap_moves)+len(radial)!=len(moves):
        raise ValueError('Choose cylindrical bore walls and one or both stock end caps.')
    tolerance = max(4.e-7, 2.e-9*body.bounding_box().size.length)
    caps = _find_caps(body,cap_moves,tolerance)
    walls = _passage_walls(body,caps)
    ordered = {}
    for face,distance in radial:
        matches = [i for i,wall in enumerate(walls) if wall.is_same(face)]
        if len(matches)!=1 or matches[0] in ordered:
            raise ValueError(_MOUTH_ERROR)
        ordered[matches[0]] = distance

    review = review_native_through_passages(body,walls)
    radial_by_face = {review.pick_indices[i]:distance for i,distance in ordered.items()}
    supports, untouched = [], []
    selected = set()
    for passage in review.passages:
        changed = passage.faces & radial_by_face.keys()
        if not changed:
            untouched.append(passage)
            continue
        model,ends = _proved_bore(review,passage)
        if not all(any(_same_plane(end,cap,tolerance) for cap in caps) for end in ends):
            raise ValueError(_MOUTH_ERROR)
        face, = changed
        supports.append(_shift_radius(model,radial_by_face[face],tolerance))
        selected.add(face)
    if selected != radial_by_face.keys():
        raise ValueError(_MOUTH_ERROR)

    blank = close_reviewed_passages(review)
    original_caps = _remap_caps(blank,caps,tolerance)
    distances = tuple(next((d for face,d in cap_moves if cap.is_same(face)),0.) for cap in caps)
    moved_caps = tuple(cap.translate(cap.normal_at()*distance)
                       for cap,distance in zip(original_caps,distances,strict=True))
    blank = offset_prismatic_caps(blank,tuple(zip(original_caps,distances,strict=True)))
    shifted = tuple(_shift_bore(support,original_caps,moved_caps,tolerance) for support in supports)
    plugs = tuple(round_band(support,support.start,support.end) for support in shifted)
    unchanged = _adjust_plugs(replace(review,passages=tuple(untouched)),caps,distances,tolerance)
    return _cut_reviewed_bores(body,blank,(*plugs,*unchanged),shifted,caps,moved_caps,tolerance)


def _cut_reviewed_bores(body, blank, plugs, supports, original_caps, caps, tolerance):
    lateral = tuple(face for face in blank.faces()
                    if not any(_same_plane(face,cap,tolerance) for cap in caps))
    for tool in plugs:
        if (not tool.is_valid or any(face.distance_to(tool) <= tolerance for face in lateral)
                or not math.isclose(_volume_of_common(blank,tool,curved=True),_volume(tool),
                                    rel_tol=5.e-8,abs_tol=1.e-7)):
            raise ValueError(_CLEARANCE_ERROR)
    if any(a.distance_to(b) <= tolerance for a,b in combinations(plugs,2)):
        raise ValueError(_CLEARANCE_ERROR)
    results = tuple(blank.cut(*plugs).solids())
    volume = _volume(blank)-sum(map(_volume,plugs))
    if (len(results) != 1 or not results[0].is_valid or len(results[0].faces()) != len(body.faces())
            or len(results[0].shells()) != len(body.shells())
            or not math.isclose(_volume(results[0]),volume,rel_tol=5.e-8,abs_tol=1.e-7)):
        raise ValueError('The normal offsets did not retain the reviewed bore and stock topology.')
    result, = results
    for original,target in zip(original_caps,caps,strict=True):
        candidates = tuple(face for face in result.faces() if _same_plane(face,target,tolerance)
                           and len(face.inner_wires()) == len(original.inner_wires())
                           and _area_and_topology(cad.Face(face.outer_wire()),
                                                  cad.Face(target.outer_wire()),tolerance))
        if len(candidates) != 1:
            raise ValueError('The normal offsets did not keep both stock caps and their opening counts.')
    if any(not _has_bore(result,support,tolerance) for support in supports):
        raise ValueError('The rebuilt bore did not keep its exact axis, extent, and requested radius.')
    return result

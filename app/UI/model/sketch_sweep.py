"""Resolve a saved sketch path and build a solid sweep."""
from collections import Counter
from copy import deepcopy
import math

import build123d as cad

from UI.model.sketch_offset import order_offset_chain
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.solid_operations import combine_solid


def sweep_curves(graph_results):
    for feature_id, sketch in graph_results.items():
        curves = projectable_sketch_curves(sketch)
        counts = Counter(name for name, _ in curves)
        for name, edge in curves:
            if counts[name] == 1 and edge.length > 1e-6:
                yield (feature_id, name), edge


def sweep_chain(path, results):
    if (not isinstance(path, list) or not 1 <= len(path) <= 1000
            or any(not isinstance(ref, list) or len(ref) != 2
                   or not all(isinstance(value, str) and value for value in ref) for ref in path)):
        raise ValueError('Select a chain of sketch segments.')
    refs = list(map(tuple, path))
    if len(set(refs)) != len(refs):
        raise ValueError('The same path segment was selected more than once.')
    curves = dict(sweep_curves({ref[0]: results[ref[0]] for ref in refs if ref[0] in results}))
    if any(ref not in curves for ref in refs):
        raise ValueError('A sweep path segment is missing or ambiguous.')
    edges = {ref: curves[ref] for ref in refs}
    try:
        ordered = order_offset_chain(edges, refs[0])
    except ValueError as exc:
        raise ValueError('Select a single connected sweep path without branches.') from exc
    return [edges[ref].reversed() if reverse else edges[ref] for ref, reverse in ordered]


def build_sketch_sweep(profile, path, results, base=None, *, orientation='follow', twist=0., guide=None,
                       support=None, operation='new_body'):
    segments = sweep_chain(path, results)
    normal = profile.normal_at()
    origin = profile.center()

    def starts_on_profile(edge, end):
        return (abs((edge.position_at(end) - origin).dot(normal)) <= 1e-6
                and abs(edge.tangent_at(end).dot(normal)) > 1e-6)

    if not starts_on_profile(segments[0], 0):
        if not starts_on_profile(segments[-1], 1):
            raise ValueError('The sweep path must start or end on the profile plane and leave it at that point.')
        segments = [edge.reversed() for edge in reversed(segments)]
    wire = cad.Wire(segments)
    if not wire.is_valid or len(wire.edges()) != len(segments):
        raise ValueError('The selected segments do not form a valid sweep path.')
    if orientation not in ('follow', 'parallel', 'frenet'):
        raise ValueError('Choose a sweep orientation.')
    if not math.isfinite(twist) or abs(twist) > 3600:
        raise ValueError('Sweep twist must be between −3600° and 3600°.')
    controls = sum((bool(guide), bool(twist), support is not None))
    if controls > 1 or controls and orientation != 'follow':
        raise ValueError('Use Follow path and choose one of twist, guide rail or guide surface.')
    rail = None
    if guide:
        if set(map(tuple, guide)) & set(map(tuple, path)):
            raise ValueError('Choose a guide rail distinct from the main path.')
        rail = cad.Wire(sweep_chain(guide, results))
        if (rail.position_at(1) - wire.position_at(0)).length < (rail.position_at(0) - wire.position_at(0)).length:
            rail = rail.reversed()
    if support is not None:
        solid = _surface_sweep(profile, segments, support)
    else:
        try:
            if twist:
                solid = _twisted_sweep(profile, wire, twist)
            else:
                solid = cad.sweep(profile, path=wire, transition=cad.Transition.RIGHT, binormal=rail,
                                  normal=normal if orientation == 'parallel' else None, is_frenet=orientation == 'frenet')
        except (ValueError, RuntimeError) as exc:
            raise ValueError('Could not sweep this profile along the selected path.') from exc
    if len(solid.solids()) != 1 or not solid.is_valid or solid.volume <= 1e-9:
        raise ValueError('The sweep did not produce one valid solid.')
    return combine_solid(solid, operation, base)


def _surface_sweep(profile, segments, support):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_RightCorner
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipeShell
    from OCP.ShapeFix import ShapeFix_Edge

    tolerance = max(support.bounding_box().diagonal * 1.e-7, 1.e-6)
    if any(support.distance_to(cad.Vertex(*edge.position_at(i / 16))) > tolerance
           for edge in segments for i in range(17)):
        raise ValueError('The entire sweep path must lie on the guide surface.')
    edges = deepcopy(segments)
    edge_fix = ShapeFix_Edge()
    for edge in edges:
        edge_fix.FixAddPCurve(edge.wrapped, support.wrapped, False, tolerance)
    path = cad.Wire(edges)

    def sweep_contour(contour):
        maker = BRepOffsetAPI_MakePipeShell(path.wrapped)
        if not maker.SetMode(support.wrapped):
            raise ValueError('The guide surface cannot orient the selected path.')
        maker.SetTransitionMode(BRepBuilderAPI_RightCorner)
        maker.Add(contour.wrapped, False, False)
        maker.Build()
        if not maker.IsDone() or not maker.MakeSolid():
            raise ValueError('The guide surface sweep could not form a closed solid.')
        return cad.Solid(maker.Shape())

    solid = sweep_contour(profile.outer_wire())
    holes = [sweep_contour(contour) for contour in profile.inner_wires()]
    return solid.cut(*holes) if holes else solid


def _twisted_sweep(profile, path, angle):
    origin, initial = path.position_at(0), path.tangent_at(0).normalized()
    contours = [profile.outer_wire(), *profile.inner_wires()]
    sections = [[contour] for contour in contours]
    count = max(6, math.ceil(abs(angle) / 18))
    for index in range(1, count + 1):
        ratio = index / count
        location, tangent = path.position_at(ratio), path.tangent_at(ratio).normalized()
        rotation = initial.cross(tangent)
        tilt = math.degrees(math.atan2(rotation.length, initial.dot(tangent)))
        if rotation.length < 1e-10 and tilt > 1e-6:
            raise ValueError('Twist is ambiguous where the sweep path reverses direction.')
        for contour, copies in zip(contours, sections):
            moved = contour.rotate(cad.Axis(origin, rotation), tilt) if rotation.length >= 1e-10 else contour
            moved = moved.translate(location - origin).rotate(cad.Axis(location, tangent), angle * ratio)
            copies.append(moved)
    solid, *holes = (cad.Solid.sweep_multi(copies, path, make_solid=True) for copies in sections)
    return solid.cut(*holes) if holes else solid

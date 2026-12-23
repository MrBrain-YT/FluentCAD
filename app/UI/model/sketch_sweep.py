"""Resolve a saved sketch path and build a solid sweep."""
from collections import Counter
from copy import deepcopy
import math

import build123d as cad

from UI.model.finite_curve_path import finite_path_prefix
from UI.model.sketch_offset import order_offset_chain
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.solid_operations import combine_solid


SOLID_PATH_CHAIN = 'sweep_model_chain'
RAIL_PREFIX = 'synchronized_rail_prefix'
MAX_MODEL_SWEEP_EDGES = 16


def sweep_model_path(references, chain, results, names, *, tolerance=0.05):
    from UI.model.plane_along_path import resolve_path_chain, resolve_path_frame

    if type(chain) is not bool:
        raise ValueError('Invalid native Sweep path chain setting.')
    expected = (3 <= len(references) <= MAX_MODEL_SWEEP_EDGES + 1 if chain else len(references) == 2)
    if (not expected or any(not isinstance(ref, dict) for ref in references)
            or any(ref.get('kind') != 'edge' for ref in references[:-1])
            or references[-1].get('kind') != 'vertex'):
        raise ValueError('Select stable model edges and one saved start vertex for Sweep.')
    if chain:
        edges, _ = resolve_path_chain(references, results, names, tolerance=tolerance)
        return tuple(edges)
    edge, start, _ = resolve_path_frame(references, results, names, extended=True, tolerance=tolerance)
    return (edge if (edge.position_at(0.) - start).length <= 1.e-7 else edge.reversed(),)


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
                       support=None, operation='new_body', fraction=1., model_edge=None, model_path=None,
                       taper=0., scaling='none', scope_indices=None, rail_prefix=False,
                       model_guide=None, circular_rail=False, certified_surface=False, exact_parallel=False, exact_parallel_taper=False, polygon_parallel_taper=False, curved_rail_scale=False, interior_guide=False, spatial_rail_rotation=False, planar_normal_rail=False, closed_circular_rail=False, exact_parallel_twist=False, synchronized_rail=None, round_guide_path=False):
    if (type(fraction) not in (int, float) or not math.isfinite(fraction) or not 0 < fraction <= 1):
        raise ValueError('Sweep Distance must be greater than zero and at most one.')
    if model_edge is not None and path:
        raise ValueError('Choose a sketch path or a model edge, not both.')
    if model_path is not None and (model_edge is not None or path):
        raise ValueError('Choose one sketch path, model edge or model edge chain.')
    if model_path is not None:
        if (not isinstance(model_path, (list, tuple)) or not 1 <= len(model_path) <= MAX_MODEL_SWEEP_EDGES
                or any(not isinstance(edge, cad.Edge) or edge.is_closed for edge in model_path)):
            raise ValueError('Choose one finite open model path.')
        segments = list(model_path)
    else:
        segments = [model_edge] if model_edge is not None else sweep_chain(path, results)

    if guide and model_guide is not None:
        raise ValueError('Choose one sketch guide or one native model guide.')
    native_guide = model_guide is not None
    has_guide = bool(guide) or native_guide
    if (synchronized_rail is not None and
            (synchronized_rail not in ('scale','stretch','rotate') or not has_guide or orientation!='parallel'
             or support is not None or any((twist,taper,circular_rail,closed_circular_rail,rail_prefix,
                 exact_parallel,exact_parallel_taper,polygon_parallel_taper,exact_parallel_twist,
                 curved_rail_scale,spatial_rail_rotation,planar_normal_rail,certified_surface,interior_guide,round_guide_path))
             or scaling != 'none')):
        raise ValueError('Exact Synchronized Rail needs Parallel orientation, one guide, and no competing controls.')
    if type(circular_rail) is not bool or circular_rail and not has_guide:
        raise ValueError('The circular guide mode needs one guide rail.')
    if (type(closed_circular_rail) is not bool or closed_circular_rail
            and (not circular_rail or native_guide or model_edge is not None or model_path is not None or rail_prefix)):
        raise ValueError('Closed Circular Rail needs one full sketch circle in each selection field.')
    if (type(curved_rail_scale) is not bool or curved_rail_scale and
            (not has_guide or circular_rail or rail_prefix or scaling not in ('scale','stretch'))):
        raise ValueError('Exact Curved Rail requires one guide, Scale or Stretch, without other synchronized modes.')
    if (type(spatial_rail_rotation) is not bool or spatial_rail_rotation
            and (not curved_rail_scale or scaling != 'scale')):
        raise ValueError('Exact Spatial Rail rotation requires Exact Curved Rail with Scale.')
    if (type(planar_normal_rail) is not bool or planar_normal_rail
            and (not has_guide or circular_rail or curved_rail_scale or rail_prefix or scaling != 'stretch')):
        raise ValueError('Exact Normal Rail needs one guide and Stretch without other rail modes.')
    if native_guide and (not isinstance(model_guide, (tuple, list)) or not model_guide
                         or any(not isinstance(edge, cad.Edge) or edge.is_closed for edge in model_guide)):
        raise ValueError('Choose an open native model guide.')
    normal = profile.normal_at()
    origin = profile.center()

    def starts_on_profile(edge, end):
        return (abs((edge.position_at(end) - origin).dot(normal)) <= 1e-6
                and abs(edge.tangent_at(end).dot(normal)) > 1e-6)

    if not closed_circular_rail and not starts_on_profile(segments[0], 0):
        if not starts_on_profile(segments[-1], 1):
            raise ValueError('The sweep path must start or end on the profile plane and leave it at that point.')
        segments = [edge.reversed() for edge in reversed(segments)]
    if type(rail_prefix) is not bool or rail_prefix and not has_guide:
        raise ValueError('Synchronized Sweep trimming requires a guide rail.')
    if type(certified_surface) is not bool or certified_surface and support is None:
        raise ValueError('Exact guide trim requires a selected support face.')
    if (type(interior_guide) is not bool or interior_guide and
            (not certified_surface or support is None or support.geom_type==cad.GeomType.PLANE)):
        raise ValueError('Exact Interior Guide requires a reviewed curved guide surface.')
    if (type(round_guide_path) is not bool or round_guide_path and
            (not certified_surface or interior_guide)):
        raise ValueError('Round Guide Path requires a separate exact round guide surface.')
    if certified_surface and support.geom_type != cad.GeomType.PLANE:
        from UI.model.sweep_guide_certificate import certify_native_curved_edges

        # Certify the original native incidences before shortening creates
        # new edges. Every prefix of a native face edge remains on the face.
        if round_guide_path:
            from UI.model.sweep_round_guide_path import certify_round_guide_path
            certify_round_guide_path(segments, support)
        elif interior_guide:
            from UI.model.sweep_interior_guide import certify_interior_guide
            certify_interior_guide(segments,support)
        else:
            certify_native_curved_edges(segments,support)
    if fraction < 1 and not has_guide:
        segments = finite_path_prefix(segments, fraction)
    if certified_surface and support.geom_type == cad.GeomType.PLANE:
        if round_guide_path:
            raise ValueError('Round Guide Path needs a curved guide face.')
        from UI.model.sweep_guide_certificate import certify_planar_guide

        certify_planar_guide(segments, support)
    wire = cad.Wire(segments)
    if not wire.is_valid or len(wire.edges()) != len(segments):
        raise ValueError('The selected segments do not form a valid sweep path.')
    if (type(polygon_parallel_taper) is not bool
            or polygon_parallel_taper and (not exact_parallel or exact_parallel_taper)):
        raise ValueError('Choose one taper law with Exact Parallel Translation.')
    if (type(exact_parallel_taper) is not bool
            or exact_parallel_taper and not exact_parallel):
        raise ValueError('Exact Parallel Taper requires Exact Parallel Translation.')
    if (type(exact_parallel) is not bool or exact_parallel and
            (orientation != 'parallel' or has_guide or support is not None or twist
             or taper and not (exact_parallel_taper or polygon_parallel_taper))):
        raise ValueError('Exact Parallel Sweep requires Parallel orientation without twist, taper or guides.')
    if (type(exact_parallel_twist) is not bool or exact_parallel_twist and
            (orientation != 'parallel' or has_guide or support is not None
             or exact_parallel or taper or not twist)):
        raise ValueError('Exact Parallel Twist requires Parallel orientation, a twist angle, and no guide or taper.')
    if orientation not in ('follow', 'parallel', 'frenet'):
        raise ValueError('Choose a sweep orientation.')
    if not math.isfinite(twist) or abs(twist) > 3600:
        raise ValueError('Sweep twist must be between −3600° and 3600°.')
    if (type(taper) not in (int, float) or not math.isfinite(taper) or not -89 < taper < 89):
        raise ValueError('Sweep taper must be between −89° and 89°.')
    if scaling not in ('none', 'scale', 'stretch') or scaling != 'none' and not has_guide:
        raise ValueError('Choose a guide rail before enabling profile scaling.')
    if taper and (has_guide or support is not None or twist or orientation == 'parallel' and not (exact_parallel_taper or polygon_parallel_taper)):
        raise ValueError('Use Sweep Taper with one perpendicular path and no twist or guide.')
    controls = sum((has_guide, bool(twist), support is not None))
    if controls > 1 or controls and orientation != 'follow' and not exact_parallel_twist and synchronized_rail is None:
        raise ValueError('Use Follow path and choose one of twist, guide rail or guide surface.')
    rail = None
    exact_round = None
    exact_curved = None
    if has_guide:
        if guide and set(map(tuple, guide)) & set(map(tuple, path)):
            raise ValueError('Choose a guide rail distinct from the main path.')
        guide_edges = tuple(model_guide) if native_guide else tuple(sweep_chain(guide, results))
        if synchronized_rail is not None:
            from UI.model.sweep_synchronized_curved_rail import exact_synchronized_rail

            exact_curved = exact_synchronized_rail(profile, segments, guide_edges, synchronized_rail, fraction)
        elif planar_normal_rail:
            from UI.model.sweep_planar_normal_rail import exact_planar_normal_rail

            exact_curved = exact_planar_normal_rail(profile, segments, guide_edges, fraction)
        elif curved_rail_scale:
            from UI.model.sweep_curved_rail import exact_curved_rail_sweep

            exact_curved = exact_curved_rail_sweep(profile,segments,guide_edges,scaling,fraction,spatial=spatial_rail_rotation)
        elif circular_rail:
            from UI.model.sweep_model_rail import matched_circular_transport, matched_closed_circular_transport

            match = matched_closed_circular_transport if closed_circular_rail else matched_circular_transport
            exact_round = match(profile, segments, guide_edges)
        else:
            if native_guide:
                from UI.model.sweep_model_rail import collinear_rail_chain, oriented_native_wire

                rail = oriented_native_wire(profile, segments, guide_edges)
                if fraction < 1. or scaling != 'none':
                    first = rail.position_at(0.)
                    ordered = tuple(rail.order_edges())
                    if (ordered[0].position_at(0.)-first).length > 1.e-7:
                        ordered = tuple(edge.reversed() for edge in reversed(ordered))
                    merged = collinear_rail_chain(ordered)
                    if len(merged) == 1:
                        rail = cad.Wire(merged)
                    segments = collinear_rail_chain(segments)
            else:
                rail = cad.Wire(guide_edges)
            if fraction < 1.:
                if not rail_prefix:
                    raise ValueError('Use the full path with a guide rail.')
                segments, rail = _synchronized_straight_prefix(profile, segments, rail, fraction)
                wire = cad.Wire(segments)
            elif not native_guide and (rail.position_at(1) - wire.position_at(0)).length < (
                    rail.position_at(0) - wire.position_at(0)).length:
                rail = rail.reversed()
    if exact_parallel_twist:
        from UI.model.sweep_exact_parallel_twist import exact_parallel_twist as twist_sweep

        solid = twist_sweep(profile, segments, twist)
    elif exact_parallel:
        from UI.model.parallel_sweep_native import exact_parallel_sweep

        solid = exact_parallel_sweep(profile, segments,
                                     taper=taper if exact_parallel_taper or polygon_parallel_taper else None,
                                     polygon_taper=polygon_parallel_taper)
    elif exact_curved is not None:
        solid = exact_curved
    elif exact_round is not None:
        # Constant spacing on matched concentric arcs makes both Scale and
        # Stretch identical to the unscaled analytic transport.
        solid = exact_round.result(profile, fraction)
    elif taper:
        solid = _tapered_straight_sweep(profile, segments, taper)
    elif scaling != 'none':
        solid = _scaled_straight_rail_sweep(profile, segments, rail, scaling)
    elif support is not None:
        solid = _surface_sweep(profile, segments, support, certified=certified_surface)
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
    if scope_indices is not None:
        from UI.model.extrude_cut_scope import scoped_boolean

        return scoped_boolean(base, solid, scope_indices, operation, label='Sweep')
    return combine_solid(solid, operation, base)


def _straight_section(profile, segments, label):
    if len(segments) != 1 or segments[0].geom_type != cad.GeomType.LINE:
        raise ValueError(f'{label} requires one straight path.')
    edge, = segments
    direction = edge.tangent_at(0).normalized()
    if abs(direction.dot(profile.normal_at())) < 1 - 1.e-8:
        raise ValueError(f'{label} requires a section perpendicular to the path.')
    return edge.position_at(0), direction, edge.length


def _synchronized_straight_prefix(profile, segments, rail, fraction):
    """Truncate a straight rail at the same axial station as its main path."""
    start, direction, length = _straight_section(profile, segments, 'Synchronized guide rail trim')
    curves = rail.edges()
    if len(curves) != 1 or curves[0].geom_type != cad.GeomType.LINE:
        raise ValueError('Synchronized trimming requires one straight guide rail.')
    first, last = rail.position_at(0.), rail.position_at(1.)
    a, b = (first - start).dot(direction), (last - start).dot(direction)
    tolerance = max(1.e-7, 1.e-9 * max(length, (first - start).length, (last - start).length))
    if abs(b) <= tolerance and abs(a - length) <= tolerance:
        first, last, a, b = last, first, b, a
    if abs(a) > tolerance or abs(b - length) > tolerance:
        raise ValueError('The rail must meet the start and end planes of the complete path.')
    # The guide endpoint interpolation uses the exact station projected on
    # the main path, not its own independent arc-length fraction.
    station = fraction * length
    travel = (station - a) / (b - a)
    if not 0. < travel < 1.:
        raise ValueError('The guide cannot reach the requested sweep station.')
    target = first + (last - first) * travel
    # Compute the perpendicular separation independently before building
    # any sweep. A rail that reaches the main path has no stable direction.
    x = first - start - direction * a
    y = last - start - direction * b
    change = y - x
    closest = (max(0., min(travel, -x.dot(change) / change.dot(change)))
               if change.length > tolerance else 0.)
    if (x + change * closest).length <= tolerance:
        raise ValueError('The guide rail intersects the swept path before the chosen end.')
    prefix = cad.Edge.make_line(start, start + direction * station)
    trimmed = cad.Wire([cad.Edge.make_line(first, target)])
    if not prefix.is_valid or not trimmed.is_valid:
        raise ValueError('Could not retain the exact synchronized straight paths.')
    return [prefix], trimmed


def _tapered_straight_sweep(profile, segments, taper):
    start, direction, length = _straight_section(profile, segments, 'Sweep Taper')
    try:
        # Keep the actual tapered prism, not an angle-dependent sampled loft.
        solid = cad.extrude(profile, amount=length, dir=direction, taper=taper)
    except (ValueError, RuntimeError) as exc:
        raise ValueError('The taper collapses the section. Reduce the angle or the distance.') from exc
    caps = [face for face in solid.faces() if face.geom_type == cad.GeomType.PLANE and
            abs((face.center() - start).dot(direction) - length) <= 1.e-7 * max(1., length)
            and abs(face.normal_at().dot(direction)) > 1 - 1.e-8]
    if len(caps) != 1 or caps[0].area <= 1.e-9 or len(caps[0].inner_wires()) != len(profile.inner_wires()):
        raise ValueError('The taper collapses or splits a contour before the end of the path.')
    return solid


def _scaled_straight_rail_sweep(profile, segments, rail, scaling):
    start, direction, length = _straight_section(profile, segments, 'Guide rail scaling')
    if len(rail.edges()) != 1 or rail.edges()[0].geom_type != cad.GeomType.LINE:
        raise ValueError('Scale and Stretch currently require one straight guide rail.')
    end = start + direction * length
    first, last = rail.position_at(0) - start, rail.position_at(1) - end
    tolerance = 1.e-7 * max(1., length, first.length, last.length)
    if abs(first.dot(direction)) > tolerance or abs(last.dot(direction)) > tolerance:
        raise ValueError('The guide rail must meet the planes at both path endpoints.')
    if min(first.length, last.length) <= tolerance or first.cross(last).length > tolerance * first.length or first.dot(last) <= 0:
        raise ValueError('The guide rail must stay on one side of the path without crossing or rotating.')
    scale = last.length / first.length
    if not 1.e-3 <= scale <= 1.e3:
        raise ValueError('The guide rail creates a section scale outside 0.001 to 1000.')
    if math.isclose(scale, 1., abs_tol=1.e-12, rel_tol=0.):
        # Constant spacing produces an exact prismatic sweep, not a
        # rational loft between two equal sections. Keep native circles
        # and avoid coarse mass quadrature for unchanged inner contours.
        return cad.Solid.extrude(profile, direction * length)
    y_scale = scale if scaling == 'scale' else 1.
    frame = cad.Plane(start, x_dir=first.normalized(), z_dir=direction)
    matrix = cad.Matrix([[scale, 0, 0, 0], [0, y_scale, 0, 0], [0, 0, 1, length]])

    def contour(wire):
        from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert
        from OCP.TopoDS import TopoDS

        # Use the same exact rational representation at both ends. Joining
        # an analytic circle directly to an affine-transformed spline can
        # reparameterize one end and bulge the ruled section.
        local = frame.to_local_coords(wire)
        rational = cad.Wire(TopoDS.Wire_s(BRepBuilderAPI_NurbsConvert(local.wrapped, True).Shape()))
        first = frame.from_local_coords(rational)
        final = frame.from_local_coords(rational.transform_geometry(matrix))
        return cad.Solid.make_loft([first, final], ruled=True)

    try:
        body = contour(profile.outer_wire())
        inner = [contour(wire) for wire in profile.inner_wires()]
        if any(not item.is_valid or item.volume <= 1.e-9 for item in inner):
            raise ValueError('An inner swept contour is invalid.')
        result = body.cut(*inner) if inner else body
    except (ValueError, RuntimeError) as exc:
        raise ValueError('The scaled guide rail did not form a valid section.') from exc
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    # An affine section changes area by x(t)*y(t). Independently
    # integrate that polynomial and compare against adaptive B-rep mass
    # properties. Default mass quadrature can be coarse on rational lofts.
    if not hasattr(result, 'solids') or len(result.solids()) != 1 or not result.is_valid:
        raise ValueError('The scaled guide rail did not produce one valid solid.')
    area, volume = GProp_GProps(), GProp_GProps()
    BRepGProp.SurfaceProperties_s(profile.wrapped, area, 1.e-10)
    BRepGProp.VolumeProperties_s(result.wrapped, volume, 1.e-10)
    dx, dy = scale - 1., y_scale - 1.
    expected = area.Mass() * length * (1. + (dx + dy) / 2. + dx * dy / 3.)
    observed = volume.Mass()
    if (not math.isfinite(expected) or not math.isfinite(observed)
            or abs(observed - expected) > 2.e-6 * max(1., expected)):
        raise ValueError('The scaled guide rail did not preserve the requested section law.')
    return result


def _surface_sweep(profile, segments, support, *, certified=False):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_RightCorner
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipeShell
    from OCP.ShapeFix import ShapeFix_Edge

    tolerance = max(support.bounding_box().diagonal * 1.e-7, 1.e-6)
    if not certified and any(support.distance_to(cad.Vertex(*edge.position_at(i / 16))) > tolerance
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


def has_v45_sweep_options(manifest):
    from UI.model.snapshot import _snapshot_graph_records

    for graph in _snapshot_graph_records(manifest):
        if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
            continue
        for row in graph['features']:
            if isinstance(row, dict) and row.get('kind') == 'sweep':
                parameters = row.get('parameters')
                if isinstance(parameters, dict) and {'fraction', 'solid_path', 'face_profile', 'sweep_taper', 'rail_scaling', 'sweep_body_scope'}.intersection(parameters):
                    return True
    return False

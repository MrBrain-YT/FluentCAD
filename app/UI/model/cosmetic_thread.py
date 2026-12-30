"""Generate read-only thread traces on the exact selected cylindrical face."""
import math

import build123d as cad
from UI.model.solid_details import thread_span


def cosmetic_thread_lines(face, pitch, depth, offset=0., length=None, *, designation=None, tolerance=None,
                          reverse=False, left=False, standard='iso_metric', station_start=None, station_end=None,
                          thread_class_profile=None):
    axis, start, _radius, radius, internal, pitch, _depth, length = thread_span(
        face, pitch, depth, offset, length, designation=designation, tolerance=tolerance, reverse=reverse,
        standard=standard, station_start=station_start, station_end=station_end, cosmetic=True,
        thread_class_profile=thread_class_profile)
    plane = cad.Plane(start, z_dir=axis.direction)
    axis_dir, u, v = plane.z_dir, plane.x_dir, plane.y_dir
    handedness = -1. if left else 1.
    # Lift the trace just off the coincident surface towards open air.
    # Test the unlifted positions against the trimmed BRep face.
    lift = max(1e-5, radius * 2e-5) * (-1 if internal else 1)

    def point_at(distance):
        angle = math.tau * (handedness * distance / pitch + .11)
        outward = u * math.cos(angle) + v * math.sin(angle)
        point = start + axis_dir * distance + outward * radius
        return face.is_inside(point, tolerance=1e-6), tuple(point + outward * lift)

    return sample_trimmed_thread(point_at, 0., length, pitch)


def sample_trimmed_thread(point_at, first, last, pitch):
    samples = min(4800, max(8, math.ceil((last - first) * 24 / pitch)))

    def boundary(low, high, keep_high):
        for _ in range(13):
            mid = (low + high) / 2
            inside, _ = point_at(mid)
            if inside == keep_high:
                high = mid
            else:
                low = mid
        return point_at(high if keep_high else low)[1]

    runs, run = [], []
    last_d, last_inside = first, False
    for i in range(samples + 1):
        distance = first + (last - first) * i / samples
        inside, point = point_at(distance)
        if inside:
            if i > 0 and not last_inside:
                run.append(boundary(last_d, distance, True))
            run.append(point)
        elif last_inside:
            run.append(boundary(last_d, distance, False))
            if len(run) > 1:
                runs.append(tuple(run))
            run = []
        last_d, last_inside = distance, inside
    if len(run) > 1:
        runs.append(tuple(run))
    return runs


def document_thread_traces(graph, part):
    """Only annotate active results whose original cylindrical face still exists.

    Do not guess successors from proximity after topology changes. This also
    prevents a cosmetic annotation from jumping to an identical neighboring
    body or being inherited by a pattern instance.
    """
    from UI.model.expressions import evaluate_expression
    from UI.model.operation_geometry import resolve_operation_geometry
    from UI.model.transforms import body_index_for_face
    from UI.model.thread_stations import resolve_thread_stations

    if graph is None or part is None or graph.latest_solid is not part:
        return
    cosmetic = [feature for feature in graph.features if feature.kind == 'thread'
                and feature.id in graph.results and feature.parameters.get('modeled') is False]
    drilled = graph.drilled_threads
    if not cosmetic and not drilled:
        return
    live = {}
    for index, face in enumerate(part.faces()):
        if face.geom_type in (cad.GeomType.CYLINDER, cad.GeomType.CONE):
            live.setdefault(hash(face.wrapped), []).append((index, face))
    for feature in cosmetic:
        args = feature.parameters
        source = graph.results.get(feature.input_id)
        if source is None:
            continue
        values = graph.values_for(feature.id)

        def number(key, default=None):
            value = args.get(key, default)
            return evaluate_expression(value, values) if isinstance(value, str) else value

        stations = resolve_thread_stations(args, graph.results)
        for row, reference in enumerate(args.get('faces', ())):
            _, face = resolve_operation_geometry(reference, source, feature.input_id,
                                                 graph.body_names.get(feature.input_id))
            match = [i for i, current in live.get(hash(face.wrapped), ()) if current.is_same(face)]
            if len(match) != 1 or (owner := body_index_for_face(part, match[0])) is None:
                continue
            lines = cosmetic_thread_lines(face, number('pitch'), number('depth'), number('offset', 0.), number('length'),
                                          designation=args.get('designation'), tolerance=args.get('tolerance'),
                                          thread_class_profile=args.get('thread_class_profile'),
                                          reverse=bool(args.get('thread_reverse_start')), left=bool(args.get('left')),
                                          standard=args.get('thread_standard', 'iso_metric'), **stations)
            if lines:
                ident = f'{feature.id}_face_{row}' if args.get('thread_face_set') else feature.id
                yield ident, owner, lines
    for feature_id, walls in drilled.items():
        by_owner = {}
        for wall in walls:
            match = [i for i, current in live.get(hash(wall.face.wrapped), ()) if current.is_same(wall.face)]
            if len(match) != 1:
                continue
            owner = body_index_for_face(part, match[0])
            if owner is not None:
                by_owner.setdefault(owner, []).extend(wall.trace_lines())
        for owner, lines in by_owner.items():
            if lines:
                yield f'{feature_id}_hole_{owner}', owner, lines

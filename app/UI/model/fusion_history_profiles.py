"""Convert rebuilt planar sketch geometry to the Fusion history format."""

from UI.model.parametric_sketch import circle_radius_name


def sketch_curves(spec, solved, length):
    """Return local XY dimensions and ordered curves, expanding polyline runs."""
    constraints = spec.get('constraints') or ()
    state = solved.constraint_status if constraints and solved is not None else None
    if constraints and state is None:
        raise ValueError('Rebuild the constrained sketch before exporting.')

    def dimension(raw, actual):
        # A constrained input can be just a starting guess. An expression
        # that still describes the result can remain editable in Fusion.
        if actual is None:
            return length(raw)
        if isinstance(raw, str):
            value = length(raw)
            if value[0] == actual:
                return value
        return length(float(actual))

    points = {}
    for name, pair in spec.get('points', {}).items():
        if len(pair) != 2:
            raise ValueError('Expected a two-dimensional sketch point.')
        # SolveResult.points is already in sketch coordinates. Tool points
        # are in world coordinates, even on a translated or tilted plane.
        xy = state.points[name] if state is not None else (None, None)
        points[name] = [dimension(v, x) for v, x in zip(pair, xy, strict=True)]

    # Snapped endpoints can differ by a small solver residual.
    aliases = {}

    def joint(name):
        while name in aliases:
            name = aliases[name]
        return name

    for entry in constraints:
        if entry.get('driven'):
            continue
        if entry['kind'] == 'coincident':
            ends = entry['entities']
        elif entry['kind'] in ('tangent_arc_arc', 'curvature_arc_arc',
                               'tangent_spline_line', 'curvature_spline_line',
                               'tangent_spline_arc', 'curvature_spline_arc',
                               'tangent_spline_spline', 'curvature_spline_spline'):
            # These continuity constraints also impose endpoint coincidence.
            ends = entry['entities'][1::2]
        else:
            continue
        a, b = map(joint, ends)
        if a != b:
            aliases[a] = b

    corners = {}

    def point(raw, *, control=False):
        if isinstance(raw, str):
            if raw not in points:
                raise ValueError(f'Missing sketch point: {raw}')
            return joint(raw)
        if not isinstance(raw, (tuple, list)) or len(raw) != 2:
            raise ValueError('Expected a two-dimensional sketch point.')
        # An unnamed Bézier handle is independent even if it lies on a vertex.
        key = object() if control else tuple(raw)
        if key not in corners:
            name = f'@vertex:{len(corners)}'
            if name in points:
                raise ValueError('Ambiguous sketch vertex.')
            points[name] = [length(v) for v in raw]
            corners[key] = name
        return corners[key]

    endpoints = {}

    def endpoint(raw):
        # A manually closed run can also have distinct names and no snap.
        # Match both coordinates and expressions, only at curve ends.
        name = point(raw)
        key = tuple(map(tuple, points[name]))
        return endpoints.setdefault(key, name)

    curves = []
    for index, entity in enumerate(spec['entities']):
        shape = entity['type']
        if entity.get('construction') or entity.get('centerline'):
            raise ValueError('Construction geometry is unsupported in this profile.')
        if shape == 'line' and len(entity['points']) >= 2:
            run = [endpoint(v) for v in entity['points']]
            curves.extend({'type': shape, 'points': [a, b]} for a, b in zip(run, run[1:]))
        elif shape == 'arc' and len(entity['points']) == 3:
            start, end, through = entity['points']
            curves.append({'type': shape, 'points': [endpoint(start), endpoint(end), point(through)]})
        elif shape == 'spline':
            poles = entity.get('points')
            if not isinstance(poles, (list, tuple)) or len(poles) != 4:
                raise ValueError('Cubic spline requires four control points.')
            # Edited ranges (curve_spans) and sketch corners retain the original poles.
            if spec.get('corners') or entity.keys() - {'type', 'points', 'construction', 'centerline'}:
                raise ValueError('Unsupported edited spline in sketch profile.')
            start, first, second, end = poles
            curves.append({'type': shape, 'points': [endpoint(start), point(first, control=True),
                                                      point(second, control=True), endpoint(end)]})
        elif shape == 'ellipse':
            if (not entity.get('is_closed', True) or 'curve_spans' in entity or not solved
                    or index >= len(solved.tools) or solved.tools[index].type != 'ellipse'):
                raise ValueError('A rebuilt full ellipse is required.')
            tool = solved.tools[index]
            center = point(entity['center'])
            x, y = (v[0] for v in points[center])
            # Use the solved axis and radii. Map both tips through the same
            # local-to-Fusion transform as the center, including reflections.
            axis = tool.major_axis_vector
            u, v = (sum(a*b for a, b in zip(axis, d, strict=True))
                    for d in (solved.plane.x_dir, solved.plane.y_dir))
            tips = [(tool.major_radius, u, v), (tool.minor_radius, -v, u)]
            if tool.minor_radius > tool.major_radius:
                tips.reverse()
            axes = []
            for radius, dx, dy in tips:
                key = f'@ellipse:{index}:{len(axes)}'
                if key in points:
                    raise ValueError('Ambiguous ellipse axis point.')
                points[key] = [length(float(x + radius*dx)), length(float(y + radius*dy))]
                axes.append(key)
            curves.append({'type': shape, 'center': center, 'axes': axes})
        elif shape == 'circle':
            radius = state.radii[circle_radius_name(index)] if state is not None else None
            curves.append({'type': shape, 'center': point(entity['center']),
                           'radius': dimension(entity['radius'], radius)})
        else:
            raise ValueError(f'Unsupported profile geometry: {shape}')
    return points, curves

"""Operands for two orthogonal sketches, a pad, a side cut and two fillets.

The native edge and surface intersection records for the two fillets are
topology-specific. A local layout supplies their connectivity and validity
domain. Reject edits outside it before producing a file.
"""

from math import atan2, dist, hypot, isclose, tau


KINDS = ['datum_plane', 'planar_sketch', 'extrude', 'fillet'] * 2


def _require(test):
    if not test:
        raise ValueError('This sketch or edge selection needs a different F3D layout.')


def _line(a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = hypot(dx, dy)
    _require(length > 1e-10)
    return (*a, dx, dy, 0., dx/length, dy/length, 0.)


def _sketch(frame, sketch, count, rest, vertical=False):
    curves = sketch['curves']
    _require([c['type'] for c in curves] == ['line'] * count + rest)

    def xy(key):
        x, y = (v[0] for v in sketch['points'][key])
        a, b, c = ((p + x*u + y*v)/10 for p, u, v in
                   zip(frame['origin'], frame['u'], frame['v'], strict=True))
        return (a, -c if vertical else b, 0.)

    lines = curves[:count]
    corners = [xy(line['points'][0]) for line in lines]
    for i, line in enumerate(lines):
        _require(len(line['points']) == 2 and
                 dist(xy(line['points'][1]), corners[(i+1) % count]) < 1e-9)
    return corners, xy, curves[count:]


def _arc(a, b, through):
    import build123d as cad

    edge = cad.Edge.make_three_point_arc(a, through, b)
    center = tuple(edge.arc_center)
    start, end = (_line(center, p)[6:] for p in (a, b))
    sweep = atan2(start[0]*end[1] - start[1]*end[0], start[0]*end[0] + start[1]*end[1]) % tau
    _require(isclose(edge.length, edge.radius*sweep, abs_tol=1e-8))
    return center, start, edge.radius, sweep


def operands(steps):
    plane, profile, pad, bevel, face, side, cut, rim = steps
    _require(all(b['source'] == a['id'] for a, b in zip(steps, steps[1:])))
    _require(plane['source'] is None and plane['frame'].get('axis') == 2 and
             dist(plane['frame']['normal'], (0, 0, 1)) < 1e-9 and
             abs(plane['frame']['origin'][2]) < 1e-9 and
             'face' in face['frame'] and dist(face['frame']['normal'], (0, 1, 0)) < 1e-9)
    _require(pad['op'] == 'new_body' and cut['op'] == 'cut' and
             [r['loops'] for r in pad.get('regions', [])] == [3] and
             [r['loops'] for r in cut.get('regions', [])] == [1, 1, 1])
    outer, xy, (cubic, arc, hole) = _sketch(plane['frame'], profile, 4, ['spline', 'arc', 'circle'])
    poly, uv, (ellipse,) = _sketch(face['frame'], side, 8, ['ellipse'], vertical=True)
    poles = [xy(k) for k in cubic['points']]
    _require(len(poles) == 4 and len(arc['points']) == 3)
    a, b, mid = (xy(k) for k in arc['points'])
    _require(dist(a, poles[0]) < 1e-9 and dist(b, poles[-1]) < 1e-9)
    center, direction, radius, sweep = _arc(a, b, mid)
    circle = xy(hole['center'])
    origin = uv(ellipse['center'])
    major, minor = (uv(key) for key in ellipse['axes'])

    def opposite(p):
        return tuple(2*c-x for c, x in zip(origin, p))

    diameters = [opposite(major), major, minor, opposite(minor)]
    axes = [_line(*diameters[i:i+2]) for i in (0, 2)]
    height = pad['distance'][0]/10
    depth = cut['distance'][0]/10
    _require(len(bevel['edges']) == len(rim['edges']) == 1)
    vertices = bevel['edges'][0].get('vertices', [])
    edge = rim['edges'][0]
    _require(len(vertices) == 2 and all(any(dist(v, (x*10, y*10, height*10)) < 1e-6
                                             for v in vertices) for x, y, _ in outer[:2]))
    _require('circle' in edge and dist(edge['circle'], (10*circle[0], 10*circle[1], 10*height)) < 1e-6
             and isclose(edge['radius'], hole['radius'][0], abs_tol=1e-7))
    _require(abs(face['frame']['origin'][1]/10 - outer[0][1]) < 1e-8 and
             depth < min(p[1] for p in outer) - outer[0][1] - 1e-6)
    values = dict(arc_center=center, arc_dir=direction, arc_radius=(radius,), arc_sweep=(sweep,),
                  circle=circle, circle_radius=(hole['radius'][0]/10,), ellipse=origin,
                  major_dir=axes[0][6:], minor_dir=axes[1][6:],
                  ellipse_radii=(dist(origin, major), dist(origin, minor)),
                  height=(height,), cut=(depth,), fillet=(bevel['radius'][0]/10,),
                  rim=(rim['radius'][0]/10,), pole_center=tuple(sum(v)/4 for v in zip(*poles)))
    for prefix, points in [('outer', outer), ('side', poly), ('pole', poles), ('tip', diameters)]:
        for i, point in enumerate(points):
            values[f'{prefix}{i}'] = point
            if prefix != 'tip' and (prefix != 'pole' or i != len(points)-1):
                values[f'{prefix}_line{i}'] = _line(point, points[(i+1) % len(points)])
    for i, axis in enumerate(axes):
        values[f'axis{i}'] = axis
    return values


def check_domain(values, fixed):
    """The cut must go through. Only free poles may move inside the stock.

    Preserve the layout's intersections by excluding the pole hull from the
    side cut and the outer blends. All other section coordinates are fixed.
    """
    for key, vector in fixed.items():
        _require(dist(values[key], vector) < 1e-9)
    left = min(values[f'outer{i}'][0] for i in range(4))
    bottom = min(values[f'outer{i}'][1] for i in range(4))
    top = max(values[f'outer{i}'][1] for i in range(4)) - values['fillet'][0]
    bound = min(values[f'side{i}'][0] for i in range(8))
    bound = min(bound, values['ellipse'][0] - max(values['ellipse_radii']))
    for i in range(4):
        x, y, _ = values[f'pole{i}']
        _require(left < x < bound and bottom < y < top)


def sketch_relations(graph):
    """Map the two local sketches to the native lines and shared vertices."""
    relations = []
    features = [f for f in graph.features if not f.suppressed]
    for index, owner, rows, vertices in (
            (1, 220, (250, 256, 262, 266), (246, 248, 254, 260)),
            (5, 400, (429, 435, 441, 447, 453, 459, 465, 469), (425, 427, 433, 439, 445, 451, 457, 463))):
        params = features[index].parameters
        lines = {}
        points = {}
        pairs = []
        for entity in params['entities']:
            ids = entity.get('points', [])
            if entity['type'] == 'line':
                pairs.extend(zip(ids, ids[1:]))
            if entity['type'] == 'arc':
                points.update(zip(ids[:2], (270, 276)))
            if entity['type'] == 'spline':
                points.update(zip(ids, (270, 272, 274, 276)))
            if entity['type'] == 'ellipse':
                points[entity['center']] = 473
        _require(len(pairs) == len(rows))
        for i, (a, b) in enumerate(pairs):
            lines[frozenset((a, b))] = rows[i]
            points[a], points[b] = vertices[i], vertices[(i+1) % len(rows)]
        for item in params.get('constraints', []):
            kind, entities = item['kind'], item['entities']
            if kind == 'coincident':
                args = tuple(points[key] for key in entities)
                _require(len(args) == 2)
                if args[0] == args[1]:
                    continue  # Joined endpoints are one native sketch point.
            else:
                _require(kind in ('horizontal', 'vertical', 'perpendicular'))
                args = tuple(lines[frozenset(pair)] for pair in entities)
                _require(len(args) == (2 if kind == 'perpendicular' else 1))
            relations.append((owner, kind, args))
    return relations


def verify_side_cut(path, source, values, relations, russian):
    """Independently decode both native feature parameters and the current solid."""
    from collections import Counter
    import json
    import build123d as cad
    from UI.model.fusion_f3d import _convert, _signature

    _convert(path.parent, path.name, 'history.cadir', russian)
    _convert(path.parent, path.name, 'solid.step', russian)
    message = ('Обратное чтение F3D не подтвердило операции или форму тела.' if russian else
               'F3D readback did not confirm the features or the solid.')
    try:
        design = json.loads((path.parent / 'history.cadir').read_text('utf-8'))['design']
        operations = Counter(f['definition']['operation']['kind'] for f in design['features'])
        actual = {p['name']: p['value']['value'] for p in design['parameters']}
        expected = {'d2': 'circle_radius', 'd3': 'arc_radius', 'd4': 'height',
                    'd7': 'fillet', 'd9': 'cut', 'd12': 'rim'}
        dimensions_ok = all(isclose(actual[name], values[key][0]*10, abs_tol=1e-8)
                            for name, key in expected.items())
        constraints = Counter(c['relation']['kind'] for c in design['sketch_constraints'])
        expected_constraints = Counter(radial=2, coincident=4)
        expected_constraints.update(kind for _, kind, _ in relations)
        body, = cad.import_step(path.parent / 'solid.step').solids()
        volume, area, bounds = _signature(body)
        v, a, b = _signature(source)
    except (ValueError, KeyError, TypeError, IndexError, RuntimeError) as exc:
        raise ValueError(message) from exc
    # ASM and OCCT trim intersecting blends differently. Reject larger
    # discrepancies even for a graph matching the same set of anchors.
    if (operations != Counter(datum=2, sketch=2, extrude=2, fillet=2)
            or not dimensions_ok or constraints != expected_constraints
            or not isclose(volume, v, rel_tol=0.0002)
            or not isclose(area, a, rel_tol=0.0002) or dist(bounds, b) > .002):
        raise ValueError(message)

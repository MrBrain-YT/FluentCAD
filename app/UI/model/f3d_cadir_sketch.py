"""Planar CADIR entities, their defining points, constraints and profile picks."""

from math import atan2, dist, isclose, radians, tau

import build123d as cad

from UI.model.constraints import arc_center_radius
from UI.model.expressions import evaluate_expression, expression_dependencies
from UI.model.f3d_cadir_parameters import identifier, options, tag
from UI.model.parametric_sketch import circle_radius_name


_X, _Y, _Z = (1, 0, 0), (0, 1, 0), (0, 0, 1)
_AXES = ('horizontal', 'vertical')


def selection(target):
    return dict(at=tag('input'), picks=tag('named', [dict(target=target)]))


def _vector(coords):
    return dict(zip('xyz', coords, strict=True))


def _point(coords):
    return dict(zip('uv', coords, strict=True))


def _operand(key):
    return tag('entity', key)


def _runs(spec, curves):
    """Keep original entity indices when the plan has expanded polylines."""
    def segments():
        for i, item in enumerate(spec['entities']):
            if item['type'] == 'circle':
                yield i, [item['center']]
            elif item['type'] == 'line':
                points = item['points']
                for pair in zip(points, points[1:]):
                    yield i, pair
            elif item['type'] == 'arc':
                yield i, item['points']
            else:
                raise ValueError(f'cadmpeg 0.7.19 cannot write {item["type"]} sketch curves.')

    for (i, run), curve in zip(segments(), curves, strict=True):
        yield i, run, curve


def _arc(points):
    """Orient the arc counterclockwise, also for a major arc or reflected sketch."""
    center, radius = arc_center_radius(*points)
    a, b, through = (atan2(y - center[1], x - center[0]) for x, y in points)
    swap = (through - a) % tau > (b - a) % tau
    if swap:
        a, b = b, a
    return dict(center=_point(center), radius=radius, start=a, end=a + (b - a) % tau), swap


class Sketch:
    def __init__(self, design, owner, step, frame, spec, parameters, *, rectangle=None):
        self.design = design
        self.parameters = parameters
        self.id = identifier('sketch', len(design['sketches']))
        self.axis = frame['axis']
        # A mirrored sketch makes the F3D writer abandon the entire extrusion
        # run. Reflect its coordinates and travel together, before building arcs.
        self.sense = 1 if frame['normal'][self.axis] > 0 else -1
        self.offset = frame['origin'][self.axis]
        # Use the same basis as Fusion on each principal plane. In particular
        # XZ uses X and -Z on the origin plane, but Z and X on an offset plane.
        xz = (_Z, _X) if self.offset else (_X, (0, 0, -1))
        self.u, self.v = ((_Y, _Z), xz, (_X, _Y))[self.axis]
        rotated = min(map(abs, self.project(frame['u']))) > 1.e-10
        if rotated and rectangle is None:
            self.u = frame['u']
            self.v = [self.sense * x for x in frame['v']]
        self.shift = self.project(frame['origin'])
        normal = [int(i == self.axis) for i in range(3)]
        origin = [x * self.offset for x in normal]
        resolved = dict(origin=_vector(origin), x_axis=_vector(self.u),
                        y_axis=_vector(self.v), z_axis=_vector(normal))
        base = tag('principal', dict(entity=('yz_plane', 'xz_plane', 'xy_plane')[self.axis]))
        support = dict(role=dict(subject='whole', relation=tag('coincident')),
                       reference=tag('picks', selection(base)))
        if self.offset:
            support['role']['relation'] = tag('offset')
            support['value'] = tag('length', tag('literal', self.offset))
        plane = tag('placed', inputs=[support], after=[], resolved=resolved, resolved_in={})
        design['sketches'].append(dict(id=self.id, owner=owner, plane=plane,
                                       solve=dict(status='current'), loops=[], **options()))
        ux, uy = self.project(frame['u'])
        vx, vy = self.project(frame['v'])
        self.axes = ((0, ux), (1, vy)) if abs(ux) > abs(uy) else ((1, uy), (0, vx))
        self.xy = {key: (ux*x[0] + vx*y[0] + self.shift[0], uy*x[0] + vy*y[0] + self.shift[1])
                   for key, (x, y) in step['points'].items()}
        self.points = {}
        self.curves = []
        self.aliases = {}
        self.references = {}
        self.centers = {}
        self.radial = set()
        self.driving_coordinates = {}
        constraints = spec.get('constraints') or []
        # The plan already replaces coincident endpoints with the same vertex.
        for c in constraints:
            if c.get('driven'):
                raise ValueError(f'Unsupported driven sketch constraint {c["kind"]}.')
            if c['kind'] in ('coincident', 'tangent_arc_arc'):
                ends = c['entities']
                a, b = map(self.joint, ends if c['kind'] == 'coincident' else ends[1::2])
                if a != b:
                    self.aliases[a] = b
        # A manually closed run can also have distinct source names for one
        # vertex. Use the same representative as the evaluated history plan.
        if rectangle is None:
            for _, run, curve in _runs(spec, step['curves']):
                if curve['type'] == 'circle':
                    continue
                for raw, name in zip(run[:2], curve['points'][:2], strict=True):
                    if isinstance(raw, str) and self.joint(raw) != self.joint(name):
                        self.aliases[self.joint(raw)] = self.joint(name)
        for curve in step['curves']:
            self.add_curve(curve)
        if rectangle is not None:
            rotation = ((ux, vx), (uy, vy)) if rotated else None
            self.rectangle(*rectangle, rotation)
        else:
            self.user_constraints(spec, step['curves'])

    def project(self, world):
        return tuple(sum(a*b for a, b in zip(world, direction, strict=True))
                     for direction in (self.u, self.v))

    def joint(self, key):
        while key in self.aliases:
            key = self.aliases[key]
        return key

    def entity(self, kind, value):
        arena = self.design['sketch_entities']
        record = dict(id=identifier('entity', len(arena)), sketch=self.id,
                      definition=tag('free', tag(kind, value)), roles=[], **options())
        arena.append(record)
        return record

    def vertex(self, key):
        key = self.joint(key)
        if key not in self.points:
            self.points[key] = self.entity('point', _point(self.xy[key]))
        return self.points[key]

    def add_curve(self, curve):
        kind = curve['type']
        if kind == 'circle':
            center = curve['center']
            value = dict(center=_point(self.xy[center]), radius=curve['radius'][0])
            roles = {'center': center}
        elif kind in ('line', 'arc'):
            keys = curve['points']
            a, b = keys[:2]
            if kind == 'arc':
                value, swap = _arc([self.xy[key] for key in keys])
                if swap:
                    a, b = b, a
                center = ('center', len(self.curves))
                self.xy[center] = tuple(value['center'].values())
            else:
                value = dict(start=_point(self.xy[a]), end=_point(self.xy[b]))
            roles = {'start': a, 'end': b}
            if kind == 'arc':
                roles['center'] = center
        else:
            raise ValueError(f'cadmpeg 0.7.19 cannot write {kind} sketch curves.')
        key = self.entity(kind, value)['id']
        for role, name in roles.items():
            self.vertex(name)['roles'].append(dict(of=key, role=tag(role)))
        if 'center' in roles:
            self.centers[key] = self.vertex(roles['center'])['id']
        self.curves.append((key, kind, value, roles))

    def region(self, face):
        """Use OCCT's selected wires, not drawing order, outline size or nesting guesses."""
        def boundary(wire):
            uses = []
            for edge in wire.order_edges():
                a, b = self.project(edge.start_point()), self.project(edge.end_point())
                geometry = edge.geom_type
                if geometry == cad.GeomType.CIRCLE:
                    center = self.project(edge.arc_center)
                    radius, length = edge.radius, edge.length
                    x, y = self.project(edge.position_at(.5))
                matches = []
                for key, kind, value, roles in self.curves:
                    if kind == 'line':
                        if geometry != cad.GeomType.LINE:
                            continue
                    else:
                        if geometry != cad.GeomType.CIRCLE:
                            continue
                        span = tau if kind == 'circle' else value['end'] - value['start']
                        if (dist(center, self.xy[roles['center']]) > 1.e-6
                                or abs(radius - value['radius']) > 1.e-6
                                or abs(length - span * value['radius']) > 1.e-6):
                            continue
                    if kind == 'circle':
                        matches.append(key)
                        continue
                    start, end = self.xy[roles['start']], self.xy[roles['end']]
                    if min(max(dist(a, start), dist(b, end)), max(dist(a, end), dist(b, start))) > 1.e-6:
                        continue
                    if kind == 'arc':
                        cx, cy = self.xy[roles['center']]
                        if (atan2(y - cy, x - cx) - value['start']) % tau > span:
                            continue
                    matches.append(key)
                if len(matches) != 1:
                    raise ValueError('Selected boundary is split, missing or ambiguous in its sketch.')
                uses.append(dict(entity=matches[0]))
            return uses

        region = dict(outer=boundary(face.outer_wire()), holes=[boundary(w) for w in face.inner_wires()])
        return selection(tag('sketch_region', dict(sketch=self.id, region=region)))

    def relation(self, kind, **fields):
        arena = self.design['sketch_constraints']
        arena.append(dict(id=identifier('constraint', len(arena)), sketch=self.id,
                          relation=tag(kind, fields), **options()))

    def distance(self, a, b, axis, raw):
        value = evaluate_expression(str(raw), self.parameters.values, expected='length')
        if value < 0:
            a, b = b, a
        if not value:
            if expression_dependencies(str(raw)) or axis == 'aligned':
                raise ValueError('A zero driving dimension cannot be preserved.')
            self.relation('vertical' if axis == 'horizontal' else 'horizontal', a=a, b=b)
            return
        self.relation('distance', a=a, b=b, along=tag(axis), value=self.parameters.dimension(raw))

    def coordinate(self, key, axis, raw):
        # Distances to the origin of the written frame are unsigned.
        key = self.joint(key)
        if (key, axis) in self.driving_coordinates:
            if self.driving_coordinates[key, axis] != raw:
                raise ValueError(f'Conflicting sketch dimensions on {key}.')
            return
        self.driving_coordinates[key, axis] = raw
        axis, sign = self.axes[axis]
        shift = self.shift[axis]
        if sign < 0:
            raw = f'-({raw})'
        if shift:
            raw = f'({raw}) + ({shift})'
        actual = self.xy[key][axis]
        if not isclose(evaluate_expression(str(raw), self.parameters.values, expected='length'),
                       actual, abs_tol=1.e-6):
            raise ValueError(f'Cannot preserve the solved coordinate of {key}.')
        self.distance(tag('frame', 'origin'), _operand(self.vertex(key)['id']), _AXES[axis], raw)

    def rectangle(self, width, height, center, rotation):
        a, b, c = (_operand(self.vertex(k)['id']) for k in 'ABC')
        self.distance(a, b, 'aligned', width)
        self.distance(b, c, 'aligned', height)
        if rotation:
            # An arbitrary in-plane rotation needs perpendicular sides and
            # the horizontal projection of the first edge to set its angle.
            sides = [_operand(k) for k, *_ in self.curves]
            for first, second in zip(sides, sides[1:]):
                self.relation('perpendicular', a=first, b=second)
            self.distance(a, b, 'horizontal', f'({width}) * ({rotation[0][0]})')
            for axis, (u, v) in enumerate(rotation):
                raw = f'({self.shift[axis]}) - (({width}) * ({u}) + ({height}) * ({v})) / 2'
                self.distance(tag('frame', 'origin'), a, _AXES[axis], raw)
            return
        for i, (key, *_) in enumerate(self.curves):
            self.relation(_AXES[self.axes[i % 2][0]], a=_operand(key))
        for axis, side in enumerate((width, height)):
            self.coordinate('A', axis, f'({center[axis]}) - ({side}) / 2')

    def reference(self, raw):
        if isinstance(raw, str):
            return self.vertex(raw)['id']
        key = tuple(self.joint(k) for k in raw)
        if key not in self.references:
            raise ValueError(f'Unresolved sketch constraint operand {raw!r}.')
        return self.references[key]

    def user_constraints(self, spec, curves):
        through = []
        for name, pair in spec.get('points', {}).items():
            self.vertex(name)
            for axis, raw in enumerate(pair):
                if isinstance(raw, str) and expression_dependencies(raw):
                    self.coordinate(name, axis, raw)
        for (i, run, curve), (key, kind, value, roles) in zip(
                _runs(spec, curves), self.curves, strict=True):
            if kind == 'circle':
                if isinstance(run[0], str):
                    self.references[self.joint(run[0]), circle_radius_name(i)] = key
                radius = spec['entities'][i]['radius']
                if isinstance(radius, str):
                    self.relation('radial', of=key, measure='radius',
                                  value=self.parameters.dimension(radius, value['radius']))
                    self.radial.add(key)
                names = [roles['center']]
            else:
                if all(isinstance(k, str) for k in run):
                    ref = tuple(self.joint(k) for k in run)
                    self.references[ref] = key
                    self.references[(ref[1], ref[0], *ref[2:])] = key
                names = curve['points']
                if kind == 'arc':
                    through.append((names[2], key))
            for name, point in zip(names, run, strict=True):
                if not isinstance(point, str):
                    for axis, raw in enumerate(point):
                        if isinstance(raw, str) and expression_dependencies(raw):
                            self.coordinate(name, axis, raw)
        for entry in spec.get('constraints') or []:
            self.constraint(entry)
        for name, key in through:
            # The third point of an arc can itself be dimensioned or shared.
            if self.joint(name) in self.points:
                self.relation('coincident', a=_operand(self.vertex(name)['id']), b=_operand(key))

    def constraint(self, entry):
        kind, refs = entry['kind'], entry['entities']
        raw = entry.get('value')
        if kind == 'coincident':
            return  # Shared defining point.
        if kind == 'fixed_curve':
            for point, position in zip(refs[0], raw, strict=True):
                if point.startswith('@circle:'):
                    self.constraint(dict(kind='radius', entities=refs, value=position))
                else:
                    self.constraint(dict(kind='fixed', entities=[point], value=position))
            return
        if kind == 'concentric_centers':
            refs = [ref[0] if len(ref) == 1 else ref for ref in refs]
        keys = [self.reference(ref) for ref in refs]
        args = list(map(_operand, keys))
        if kind in _AXES:
            axis, _ = self.axes[_AXES.index(kind)]
            self.relation(_AXES[axis], a=args[0])
        elif kind in ('parallel', 'perpendicular', 'collinear', 'concentric',
                      'concentric_arc_circle', 'concentric_arc_arc'):
            self.relation(kind.split('_')[0], a=args[0], b=args[1])
        elif kind in ('point_on_line', 'point_on_circle', 'point_on_arc'):
            self.relation('coincident', a=args[0], b=args[1])
        elif kind == 'concentric_centers':
            a, b = [self.centers.get(k, k) for k in keys]
            if a != b:
                self.relation('coincident', a=_operand(a), b=_operand(b))
        elif kind == 'arc_center_point':
            self.relation('coincident', a=_operand(self.centers[keys[0]]), b=args[1])
        elif kind == 'coincident_origin' and not any(self.shift):
            self.relation('coincident', a=args[0], b=tag('frame', 'origin'))
        elif kind in ('fixed', 'coincident_origin'):
            for axis, value in enumerate(raw if kind == 'fixed' else (0, 0)):
                self.coordinate(self.joint(refs[0]), axis, value)
        elif kind in ('equal_length', 'equal_radius', 'equal_radius_arc_circle', 'equal_radius_arc_arc'):
            self.relation('equal', members=args)
        elif kind == 'midpoint':
            self.relation(kind, point=keys[0], of=args[1])
        elif kind in ('symmetric', 'symmetric_line', 'symmetric_circle'):
            self.relation('symmetric', a=args[0], b=args[1], about=args[2])
        elif kind in ('tangent_line_circle', 'tangent_line_arc', 'tangent_arc_circle',
                      'tangent_arc_arc', 'tangent_circles_external', 'tangent_circles_internal'):
            fields = {}
            if kind in ('tangent_arc_arc', 'tangent_arc_circle'):
                fields['contact'] = tag('via', keys[1])
                args = [args[0], args[2]]
            elif len(args) == 3:
                fields['contact'] = tag('via', keys[2])
            self.relation('tangent', a=args[0], b=args[1], **fields)
        elif kind in ('distance', 'horizontal_distance', 'vertical_distance', 'center_distance',
                      'point_line_distance', 'parallel_line_distance'):
            along = dict(horizontal_distance='horizontal', vertical_distance='vertical').get(kind, 'aligned')
            if along in _AXES:
                axis, sign = self.axes[_AXES.index(along)]
                along = _AXES[axis]
                if sign < 0:
                    args.reverse()
            if kind == 'center_distance':
                args = [_operand(self.centers.get(k, k)) for k in keys]
            self.distance(*args, along, raw)
        elif kind in ('radius', 'diameter', 'arc_radius', 'arc_diameter'):
            if keys[0] in self.radial:
                raise ValueError('Multiple driving dimensions for a circle.')
            self.relation('radial', of=keys[0], measure=kind.removeprefix('arc_'),
                          value=self.parameters.dimension(raw))
        elif kind == 'angle' and not expression_dependencies(str(raw)):
            angle = evaluate_expression(str(raw), expected='angle')
            self.relation('angle', between=tag('between', args), value=tag('literal', abs(radians(angle))))
        else:
            raise ValueError(f'Unsupported sketch constraint {kind}.')

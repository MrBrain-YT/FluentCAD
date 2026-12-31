"""Restore MSketch entities and solve native region selections against the rebuilt sketch."""

from collections import Counter
from math import atan2, cos, degrees, dist, sin, tau

import build123d as cad

from UI.model.f3d_profiles_regions import _pieces, _ring, _uses
from UI.model.f3d_sketch import _AXIS, _CONTROL
from UI.model.parametric_sketch import circle_radius_name
from UI.model.profiles import native_sketch_edges


def require(condition, reason):
    if not condition:
        raise ValueError(f'Unsupported or inconsistent F3D: {reason}.')


def vector(value):
    return cad.Vector(*(value[k] for k in 'xyz'))


def frame(value):
    x, z = vector(value['x_axis']), vector(value.get('normal') or value['z_axis'])
    require(abs(x.dot(z)) < 1.e-8 and abs(x.length-1) < 1.e-8 and abs(z.length-1) < 1.e-8,
            'invalid sketch or plane basis')
    plane = cad.Plane(origin=vector(value['origin']), x_dir=x, z_dir=z)
    if 'y_axis' in value:
        require((plane.y_dir - vector(value['y_axis'])).length < 1.e-8, 'invalid plane orientation')
    return plane


def plane_args(plane):
    return dict(origin=list(plane.origin), x_dir=list(plane.x_dir), normal=list(plane.z_dir))


class Sketch:
    def __init__(self, source, support, entities, relations, identities, types, dimension):
        self.axes = source.x_dir, source.y_dir, source.z_dir
        require(source.z_dir.dot(support.z_dir) > 1-1.e-9 and
                abs((source.origin-support.origin).dot(source.z_dir)) < 1.e-6, 'sketch support mismatch')
        self.offset = support.to_local_coords(source.origin)
        self.x = cad.Vector(source.x_dir.dot(support.x_dir), source.x_dir.dot(support.y_dir), 0)
        self.y = cad.Vector(-self.x.Y, self.x.X, 0)
        self.points = {}
        self.refs = {}
        self.roles = {}
        self.curves = []
        self.tags = []
        self.tag_by_entity = {}
        self.origin = None
        self.kind = {}
        self.constraints = []
        self.dimension = dimension
        for item in entities:
            definition = item['definition']
            require(definition['kind'] == 'free', f"sketch definition {definition['kind']}")
            curve = definition['value']
            key = item['id']
            self.kind[key] = curve['kind']
            if curve['kind'] == 'point':
                name = self.refs[key] = self.point(self.uv(curve['value']))
                for role in item['roles']:
                    link = role['of'], role['role']['kind'], role['role'].get('value')
                    require(link not in self.roles, 'duplicate sketch point role')
                    self.roles[link] = name
        for item in entities:
            if self.kind[item['id']] != 'point':
                native = identities[item['native_ref']]
                require(not native.get('fixed') and native['secondary_id'] == 0,
                        'fixed or secondary sketch geometry')
                self.add(item, native, types[native['record_index']])
        require(len(set(self.tags)) == len(self.tags), 'duplicate sketch curve tag')
        for relation in relations:
            self.constrain(relation['relation'])

    def uv(self, p):
        result = self.offset + self.x*p['u'] + self.y*p['v']
        return [result.X, result.Y]

    def point(self, coords):
        name = f'p{len(self.points) + 1}'
        self.points[name] = coords
        return name

    def add(self, item, native, guid):
        key = item['id']
        kind = self.kind[key]
        data = item['definition']['value']['value']

        def point(role, coords, index=None):
            name = self.roles.get((key, role, index))
            if name is None:
                return self.point(coords)
            require(dist(self.points[name], coords) < 1.e-6, 'sketch point and curve disagree')
            return name

        i = len(self.curves)
        if kind == 'line':
            ends = [point(k, self.uv(data[k])) for k in ('start', 'end')]
            curve = dict(type=kind, points=ends)
            self.refs[key] = ends
        elif kind == 'circle':
            center = point('center', self.uv(data['center']))
            curve = dict(type=kind, center=center, radius=data['radius'])
            self.refs[key] = [center, circle_radius_name(i)]
        elif kind == 'arc':
            a, b = data['start'], data['end']
            require(0 < abs(b-a) < tau, 'arc sweep')
            if b < a:
                b += tau

            def at(t):
                c = data['center']
                return self.uv(dict(u=c['u'] + data['radius']*cos(t), v=c['v'] + data['radius']*sin(t)))

            points = [point('start', at(a)), point('end', at(b)), self.point(at((a+b)/2))]
            curve = dict(type=kind, points=points)
            self.refs[key] = points
            center = self.roles.get((key, 'center', None))
            if center:
                self.constraints.append(dict(kind='arc_center_point', entities=[points, center]))
        elif kind == 'ellipse':
            a, b = data['major']
            axis = self.x*a + self.y*b
            curve = dict(type=kind, center=point('center', self.uv(data['center'])),
                         radius_x=data['radii'][0], radius_y=data['radii'][1],
                         rotation=degrees(atan2(axis.Y, axis.X)))
            self.refs[key] = ['@curve', i]
        elif kind == 'nurbs':
            poles = data['poles']
            require(not data['periodic'] and poles['kind'] == 'rational', 'spline pole representation')
            names = [point('pole', self.uv(p['point']), j) for j, p in enumerate(poles['points'])]
            weights = [p['weight'] for p in poles['points']]
            if (data['degree'] == 3 and data['knots'] == [0]*4+[1]*4 and weights == [1]*4):
                curve = dict(type='spline', points=names)
            else:
                curve = dict(type=kind, points=names, degree=data['degree'], knots=data['knots'], weights=weights)
            self.refs[key] = names
        else:
            raise ValueError(f'Unsupported F3D sketch curve {kind}.')
        # Fusion's ellipse axes and spline handles are specialized line classes.
        # Their tail lacks the ordinary line's construction flag.
        if guid in (_AXIS, _CONTROL) or item.get('construction') is True:
            curve['construction'] = True
        else:
            require(item.get('construction') is False, 'unread sketch construction flag')
            self.tags.append(native['primary_id'])
            self.tag_by_entity[key] = native['primary_id']
        self.curves.append(curve)

    def operand(self, ref):
        if ref == dict(kind='frame', value='origin'):
            if self.origin is None:
                position = [self.offset.X, self.offset.Y]
                self.origin = self.point(position)
                self.constraints.append(dict(kind='fixed', entities=[self.origin], value=position))
            return self.origin
        require(ref['kind'] == 'entity', 'constraint operand')
        return self.refs[ref['value']]

    def axis(self, kind):
        axis = self.x if kind == 'horizontal' else self.y
        require(max(abs(axis.X), abs(axis.Y)) > 1-1.e-9, 'rotated axial constraint')
        if abs(axis.X) > .5:
            return 'horizontal', axis.X < 0
        return 'vertical', axis.Y < 0

    def constrain(self, relation):
        kind, args = relation['kind'], relation['value']
        if kind in ('horizontal', 'vertical', 'distance'):
            refs = [self.operand(args[k]) for k in ('a', 'b') if k in args]
            if kind == 'distance':
                along = args['along']['kind']
                require(along in ('aligned', 'horizontal', 'vertical'), 'distance direction')
                if along != 'aligned':
                    direction, reverse = self.axis(along)
                    if reverse:
                        refs.reverse()
                    kind = direction + '_distance'
                self.constraints.append(dict(kind=kind, entities=refs, value=self.dimension(args['value'])))
            else:
                direction, _ = self.axis(kind)
                self.constraints.append(dict(kind=direction, entities=[refs] if len(refs) == 2 else refs))
            return
        if kind == 'radial':
            key = args['of']
            measure = args['measure']
            require(measure in ('radius', 'diameter') and self.kind[key] in ('circle', 'arc'), 'radial dimension')
            name = ('arc_' if self.kind[key] == 'arc' else '') + measure
            self.constraints.append(dict(kind=name, entities=[self.refs[key]], value=self.dimension(args['value'])))
            return
        if kind == 'equal':
            members = [m['value'] for m in args['members']]
            types = {self.kind[m] for m in members}
            require(len(members) == 2 and types in ({'line'}, {'circle'}), 'equal constraint')
            kind = 'equal_length' if types == {'line'} else 'equal_radius'
        elif kind == 'midpoint':
            members = [args['point'], args['of']['value']]
        else:
            require(kind in ('parallel', 'perpendicular', 'coincident',
                             'collinear', 'concentric'), f'sketch constraint {kind}')
            operands = [args[k] for k in ('a', 'b') if k in args]
            if kind == 'coincident' and len(operands) == 2 and operands[1] == dict(kind='frame', value='origin'):
                require(self.offset.length < 1.e-7, 'translated sketch origin constraint')
                kind, operands = 'coincident_origin', operands[:1]
            require(all(v['kind'] == 'entity' for v in operands), f'{kind} operands')
            members = [v['value'] for v in operands]
            if kind == 'coincident':
                if self.kind[members[0]] != 'point':
                    members.reverse()
                require(self.kind[members[0]] == 'point', 'coincidence without point')
                other = self.kind[members[1]]
                if other == 'ellipse':
                    kind = 'point_sliding_ellipse'
                elif other in ('line', 'arc', 'circle'):
                    kind = 'point_on_' + other
                else:
                    require(other == 'point', 'coincidence target')
        self.constraints.append(dict(kind=kind, entities=[self.refs[m] for m in members]))

    def arguments(self):
        return dict(points=self.points, entities=self.curves, constraints=self.constraints)

    def profiles(self, solved, selection=None, *, region=None):
        # Use the same OCCT carrier partition and periodic seam convention as
        # the exporter. Native members are unordered, even on a single wire.
        tools = [t for t in solved.tools if not t.is_construction]
        edges = native_sketch_edges(tools, tuple(solved.plane.z_dir))
        curves = [c for c in self.curves if not c.get('construction')]
        pieces = tuple(_pieces(edges, curves, self.tags, self.axes))
        require(0 < len(solved.profiles) <= 1000, 'empty or oversized profile set')
        candidates = {}
        for i, face in enumerate(solved.profiles):
            loops = []
            for wire in (face.outer_wire(), *face.inner_wires()):
                uses = _uses(_ring(wire, face, self.axes[2], pieces))
                loops.append(sorted((u.tag, u.part, u.count) for u in uses))
            candidates[i] = loops[0], sorted(loops[1:])
        if region is not None:
            def tags(loop):
                return sorted((self.tag_by_entity[e['entity']], 1, 1) for e in loop)

            key = tags(region['outer']), sorted(map(tags, region['holes']))
            matches = [i for i, other in candidates.items() if other == key]
            require(len(matches) == 1, 'missing or ambiguous named region')
            index, = matches
            return dict(profile_index=index, profile_count=len(solved.profiles), profile_key=solved.profile_keys[index])

        def boundaries(cell):
            loops = []
            for j, ring in enumerate(cell):
                require(bool(ring.get('hole')) == (j > 0), 'invalid profile loop order')
                uses = []
                for member in ring['members']:
                    words = member['incidence_words']
                    require(member['kind'] == 3 and len(words) == 8 and words[:3] == [0]*3
                            and words[3] in (0, 1) and 1 <= words[4] <= words[5] and words[6:] == [0, 0],
                            'unknown native curve incidence')
                    uses.append((member['curve_primary_id'], words[4], words[5]))
                loops.append(sorted(uses))
            require(loops, 'empty profile')
            return loops

        exterior = boundaries(selection['regions'])
        atomic = selection.get('atomic_regions')
        cells = [boundaries(cell['loops']) for cell in atomic] if atomic else [exterior]
        require(0 < len(cells) <= len(candidates), 'invalid region count')
        if atomic:
            # Adjacent cells share a piece twice. The remaining boundary
            # must equal the selection's independent outer and hole records.
            counts = Counter(use for cell in cells for loop in cell for use in loop)
            exposed = sorted(use for use, count in counts.items() if count == 1)
            require(all(n <= 2 for n in counts.values())
                    and exposed == sorted(use for loop in exterior for use in loop), 'invalid atomic region union')
        picks = []
        for loops in cells:
            matches = [i for i, other in candidates.items() if other == (loops[0], sorted(loops[1:]))]
            require(len(matches) == 1, 'missing or ambiguous sketch region')
            index, = matches
            del candidates[index]
            picks.append(dict(profile_index=index, profile_count=len(solved.profiles),
                              profile_key=solved.profile_keys[index]))
        return picks

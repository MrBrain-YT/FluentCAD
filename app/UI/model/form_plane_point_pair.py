"""Preserve two independent native refined handles without baking the coarse cage."""
from bisect import bisect_right
from copy import deepcopy
from dataclasses import dataclass
from itertools import product


POINT_PAIR = 'interior_pair'
POINT_PAIR_ARCHIVE = 720
POINT_PAIR_AXIS = 'interior_pair_axis'
POINT_PAIR_AXIS_ARCHIVE = 721
POINT_PAIR_OBLIQUE_ARCHIVE = 731
POINT_PAIR_JOINT = 'joint_tensor'
POINT_PAIR_JOINT_ARCHIVE = 732


def oblique_pair_axis(value):
    return type(value) in (int, float) and 1.e-6 <= abs(value) <= 1.


def pair_axis_archive(args):
    axis = args[POINT_PAIR_AXIS]
    if axis == POINT_PAIR_JOINT:
        return POINT_PAIR_JOINT_ARCHIVE
    return POINT_PAIR_OBLIQUE_ARCHIVE if type(axis) in (int, float) else POINT_PAIR_AXIS_ARCHIVE


def require_oblique_offset(offset, slope):
    if offset[1] != slope * offset[0]:
        raise ValueError('Both inserted points must stay on the selected oblique direction.')



def point_pair_used(args):
    return POINT_PAIR in args


def _insert_axis(knots, net, stations, *, transpose=False):
    from UI.model.form_plane import MIN_KNOT_GAP, _insert_row

    if transpose:
        net = tuple(zip(*net, strict=True))
    for value in sorted(stations):
        if min(abs(value - knot) for knot in knots) <= MIN_KNOT_GAP:
            raise ValueError('The two inserted points need separate U and V knot positions.')
        net = tuple(_insert_row(knots, row, value) for row in net)
        idx = bisect_right(knots, value)
        knots = (*knots[:idx], value, *knots[idx:])
    if transpose:
        net = tuple(zip(*net, strict=True))
    return knots, net


@dataclass(frozen=True)
class JointFormProjection:
    diagonal_lows: tuple
    cross_intervals: tuple
    determinant_lower: float

    @property
    def loss(self):
        return 1. - min(1., *self.diagonal_lows, self.determinant_lower)


def _joint_certificate(net, u, v, slots, shifts, span):
    from UI.model.form_plane import DEGREE, FormPlaneProjectionError, FormProjectionEdge, FormProjectionWitness

    # The unshifted regular cage reproduces the identity (u,v). Both
    # inserted displacements contribute to the SAME normalized XY field.
    # Derivative splines are bounded by the signed control coefficients.
    offsets = {slot: (dx / span[0], dy / span[1])
               for slot, (dx, dy) in zip(slots, shifts, strict=True)}

    def interval(coordinate, along_v):
        knots = v if along_v else u
        name = 'V' if along_v else 'U'
        rows, cols = len(net), len(net[0])
        zero = (0., 0.)

        def edge(j, i):
            q = (j + 1, i) if along_v else (j, i + 1)
            p, k = (j, i), j if along_v else i
            change = offsets.get(q, zero)[coordinate] - offsets.get(p, zero)[coordinate]
            value = DEGREE * change / (knots[k + DEGREE + 1] - knots[k + 1])
            return FormProjectionEdge(name, (p, q), (net[j][i], net[q[0]][q[1]]), value)

        edges = tuple(edge(j, i) for j in range(rows - int(along_v))
                      for i in range(cols - int(not along_v)))
        return min(edges, key=lambda item: item.derivative), max(edges, key=lambda item: item.derivative)

    xx, xy = interval(0, False), interval(0, True)
    yx, yy = interval(1, False), interval(1, True)
    diagonal = (1. + xx[0].derivative, 1. + yy[0].derivative)
    worst_xy, worst_yx = max(product(xy, yx), key=lambda edges: edges[0].derivative * edges[1].derivative)
    cross = tuple(tuple(edge.derivative for edge in axis) for axis in (xy, yx))
    determinant_lower = diagonal[0] * diagonal[1] - worst_xy.derivative * worst_yx.derivative
    certificate = JointFormProjection(diagonal, cross, determinant_lower)
    # Along any line segment in the parameter square the average Jacobian
    # has the same entry bounds. Positive diagonal bounds and a positive
    # determinant bound make that average invertible: two distinct
    # parameters cannot have equal projected points. This is stronger
    # than checking orientation at points or tessellation vertices.
    if min(*diagonal, determinant_lower) < .15:
        raise FormPlaneProjectionError(
            (FormProjectionWitness('X', xx[0], worst_xy), FormProjectionWitness('Y', worst_yx, yy[0])),
            inserted_refinement=True, joint=certificate,
        )
    return certificate


def _oblique_certificate(net, u, v, slots, shifts, span, slope):
    from UI.model.form_plane import DEGREE, FormPlaneProjectionError, FormProjectionEdge, FormProjectionWitness

    # In unit-square coordinates the only perturbation is d*f(u,v),
    # d=(1/width,slope/height); f is the spline of authored X offsets.
    # Projection transverse to d is unchanged, and positivity of
    # 1+grad(f).d makes the map strictly increasing on every line
    # parallel to d through the convex parameter rectangle.
    amplitude = {}
    for slot, shift in zip(slots, shifts, strict=True):
        require_oblique_offset(shift, slope)
        amplitude[slot] = shift[0]

    def limiting_edge(name, pairs, knots, direction):
        def derivative(p, q, k):
            return direction * DEGREE * (amplitude.get(q, 0.) - amplitude.get(p, 0.)) / (
                knots[k + DEGREE + 1] - knots[k + 1])

        value, p, q = min((derivative(p, q, k), p, q) for p, q, k in pairs)
        points = net[p[0]][p[1]], net[q[0]][q[1]]
        return FormProjectionEdge(name, (p, q), points, min(0., value))

    rows, cols = len(net), len(net[0])
    along_u = (((j, i), (j, i + 1), i) for j in range(rows) for i in range(cols - 1))
    along_v = (((j, i), (j + 1, i), j) for j in range(rows - 1) for i in range(cols))
    witness = FormProjectionWitness('XY', limiting_edge('U', along_u, u, 1. / span[0]),
                                    limiting_edge('V', along_v, v, slope / span[1]))
    if witness.bound > .85:
        raise FormPlaneProjectionError((witness,), inserted_refinement=True, directional=True)
    return witness.bound


def _axis_certificate(net, u, v, slots, shifts, span, axis):
    from UI.model.form_plane import DEGREE, FormPlaneProjectionError, FormProjectionEdge, FormProjectionWitness

    if oblique_pair_axis(axis):
        return _oblique_certificate(net, u, v, slots, shifts, span, axis)
    if axis not in ('x','y'):
        raise ValueError('Choose a valid common axis for the two inserted points.')
    across_v = axis == 'y'
    coordinate = int(across_v)
    if any(shift[1-coordinate] != 0. for shift in shifts):
        raise ValueError('Both inserted points must move only along the chosen common axis.')
    # This is the scalar displacement grid, not a reconstruction from world
    # coordinates. Its signed entries are summed BEFORE differencing.
    # Perpendicular projection stays exactly the original parameter, so
    # positivity in the chosen direction proves global injectivity.
    along = {slot: shift[coordinate]/span[coordinate] for slot,shift in zip(slots,shifts,strict=True)}
    knots = v if across_v else u

    def slope(a,b,k):
        return DEGREE*(along.get(b,0.)-along.get(a,0.))/(knots[k+DEGREE+1]-knots[k+1])

    if across_v:
        candidates = ((slope((j,i),(j+1,i),j),(j,i),(j+1,i))
                      for j in range(len(net)-1) for i in range(len(net[j])))
    else:
        candidates = ((slope((j,i),(j,i+1),i),(j,i),(j,i+1))
                      for j in range(len(net)) for i in range(len(net[j])-1))
    value,p,q = min(candidates,key=lambda item:item[0])
    loss = max(0.,-value)
    if loss > .85:
        points = net[p[0]][p[1]],net[q[0]][q[1]]
        u_edge = FormProjectionEdge('U',(p,q),points,0. if across_v else -loss)
        v_edge = FormProjectionEdge('V',(p,q),points,-loss if across_v else 0.)
        raise FormPlaneProjectionError((FormProjectionWitness(axis.upper(),u_edge,v_edge),),
                                       inserted_refinement=True,directional=True)
    return loss


def build_point_pair(args, rows, u, v, origin, span):
    from UI.model.form_plane import MAX_SPANS, MIN_KNOT_GAP, _certify_projection, _greville, _numbers

    raw = args[POINT_PAIR]
    if not isinstance(raw, (tuple,list)) or len(raw) != 2 or any(n + 2 > MAX_SPANS for n in args['spans']):
        raise ValueError('Two independent points need room for two additional U and V spans.')
    values, cells = [], []
    old_u,old_v = _greville(u),_greville(v)
    for spec in raw:
        if not isinstance(spec, dict) or not {'cell','uv','height'} <= set(spec) <= {'cell','uv','height','in_plane'}:
            raise ValueError('Enter two authored cells and independent point displacements.')
        cell = spec['cell']
        if (not isinstance(cell,(tuple,list)) or len(cell) != 2 or any(type(i) is not int for i in cell)
                or not 0 <= cell[0] < len(old_v) - 1 or not 0 <= cell[1] < len(old_u) - 1):
            raise ValueError('Choose an interior control cell.')
        j,i = cell
        a,b = _numbers(spec['uv'],2,1.,'Insert Point U/V')
        if not (old_u[i]+MIN_KNOT_GAP < a < old_u[i+1]-MIN_KNOT_GAP
                and old_v[j]+MIN_KNOT_GAP < b < old_v[j+1]-MIN_KNOT_GAP):
            raise ValueError('Choose U/V strictly inside the selected cell and away from existing knots.')
        dz, = _numbers([spec['height']],1,10.*min(span),'inserted point height')
        dx,dy = _numbers(spec.get('in_plane',(0.,0.)),2,100000.,'inserted point X/Y offset')
        values.append((a,b,dx,dy,dz))
        cells.append((j,i))
    if cells[0] == cells[1]:
        raise ValueError('Choose a different coarse cell for the second inserted point.')
    u, net = _insert_axis(u, rows, [a for a,*_ in values])
    v, net = _insert_axis(v, net, [b for _,b,*_ in values], transpose=True)

    def slot(knots, coarse, cell, location):
        choices = [(abs(p-location),i) for i,p in enumerate(_greville(knots))
                   if coarse[cell] < p < coarse[cell+1]]
        choices.sort()
        if not choices or len(choices)>1 and abs(choices[0][0]-choices[1][0]) <= 1.e-12:
            raise ValueError('A unique new control point must fit inside each cell.')
        return choices[0][1]

    slots = [(slot(v,old_v,j,b),slot(u,old_u,i,a)) for (j,i),(a,b,*_) in zip(cells,values,strict=True)]
    if len(set(slots)) != 2:
        raise ValueError('Choose two different refined control points.')
    poles = [list(row) for row in net]
    for (j,i),(_,_,dx,dy,dz) in zip(slots,values,strict=True):
        target = tuple(q+d for q,d in zip(poles[j][i],(dx,dy,dz),strict=True))
        if any(not -100000. <= value <= 100000. for value in target):
            raise ValueError('The inserted point would leave the supported coordinate range.')
        poles[j][i] = target
    net = tuple(map(tuple,poles))
    # Certify the jointly displaced final tensor net, not each handle in
    # isolation, because signed contributions can reinforce one another.
    axis = args.get(POINT_PAIR_AXIS)
    joint = None
    if axis == POINT_PAIR_JOINT:
        joint = _joint_certificate(net, u, v, slots, [(dx, dy) for _, _, dx, dy, _ in values], span)
        bound = joint.loss
    elif POINT_PAIR_AXIS in args:
        bound = _axis_certificate(net,u,v,slots,[(dx,dy) for _,_,dx,dy,_ in values],span,axis)
    else:
        bound = max(map(sum,_certify_projection(net,u,v,origin,span,inserted_refinement=True)))
    return u,v,net,tuple((j,i,net[j][i]) for j,i in slots),bound,joint


def can_add_second_form_point(args):
    from UI.model.form_plane import FORM_PLANE_WEIGHTED_METRIC, MAX_SPANS

    primary = args.get('interior_point')
    return (isinstance(primary,dict) and primary.get('height') == 0.
            and 'verification' not in primary and not any(primary.get('in_plane',()))
            and not ({'offsets_uv', FORM_PLANE_WEIGHTED_METRIC} & args.keys())
            and all(n+2 <= MAX_SPANS for n in args['spans']))


def add_second_form_point(args, point):
    from UI.model.form_plane import form_chart

    first = form_chart(args)
    if not can_add_second_form_point(args):
        raise ValueError('Insert the second point before moving the first one.')
    draft = deepcopy(args)
    previous = draft.pop('interior_point')
    draft[POINT_PAIR] = [previous,deepcopy(point)]
    chart = form_chart(draft)
    if point['height'] or any(point.get('in_plane',())):
        raise ValueError('Place the second point before editing its displacement.')
    if any(abs(a-b)>1.e-8 for a,b in zip(first.inserted_pole,chart.inserted_points[0][2],strict=True)):
        raise ValueError('Choose a cell that does not change the first inserted handle.')
    return draft

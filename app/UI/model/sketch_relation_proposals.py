"""Small, reviewable native sketch constraints inferred from solved geometry.

Discovery is deliberately not a solver. A proposal carries its finite contact
and the exact named operands; the transaction layer proves independence and
preserves the rest of the sketch before the user can apply it.
"""
from dataclasses import dataclass
from itertools import combinations
import math

import numpy as np

from UI.model.constraints import arc_center_radius, arc_span_penalty, arc_sweep_degrees
from UI.model.sketch_constraints import segment_reference

TOUCH = 'contact'
DIRECTION = 'direction'
EQUALITY = 'equality'
CENTER = 'center'
DIMENSION = 'dimension'
DATUM = 'datum'
ANGLES_AND_GAPS = 'angles_and_gaps'
SYMMETRY = 'symmetry'
GEOMETRIC_FAMILIES = (TOUCH, DIRECTION, CENTER, EQUALITY)
CATEGORY_ORDER = {name: index for index, name in enumerate((*GEOMETRIC_FAMILIES, DIMENSION, ANGLES_AND_GAPS, DATUM, SYMMETRY))}
MAX_CURVES = 48
MAX_POINTS = 64
MAX_PER_FAMILY = 8
ANGLE_LIMIT = 3.
DISTANCE_LIMIT = .05    # native sketch coordinates are millimetres
MIN_CONTACT = 1.e-7


def _length(vector):
    return float(np.linalg.norm(vector))


def _cross(a, b):
    return float(a[0]*b[1] - a[1]*b[0])


@dataclass(frozen=True, order=True)
class ReviewCurve:
    index: int
    segment: int
    kind: str
    refs: tuple[str, ...]

    @property
    def named_points(self):
        return self.refs[:1] if self.kind == 'circle' else self.refs

    @property
    def ends(self):
        return self.refs[:2] if self.kind in ('line', 'arc') else ()

    @property
    def radii(self):
        return self.refs[1:] if self.kind == 'circle' else ()


@dataclass(frozen=True)
class Proposal:
    category: str
    kind: str
    operands: tuple
    curves: tuple[ReviewCurve, ...] = ()
    points: tuple[str, ...] = ()
    error: float = 0.
    unit: str = 'length'
    value: float | None = None
    placement: tuple[float, float] | None = None
    contact_side: int = 0
    reference_points: tuple[str, ...] = ()

    @property
    def entry(self):
        result = {'kind': self.kind, 'entities': [list(part) if isinstance(part, tuple) else part
                                                  for part in self.operands]}
        if self.value is not None:
            result['value'] = self.value
        if self.placement is not None:
            result['placement'] = list(self.placement)
        return result

    @property
    def stable_key(self):
        return self.category, self.kind, self.operands

    @property
    def affected_points(self):
        return frozenset(self.points).union(*(curve.named_points for curve in self.curves))

    @property
    def affected_radii(self):
        return frozenset().union(*(curve.radii for curve in self.curves))


def review_curve(entities, index, segment):
    if (type(index) is not int or type(segment) is not int or segment < 0
            or not 0 <= index < len(entities)):
        return None
    entity = entities[index]
    kind = entity.get('type')
    if kind not in ('arc', 'line', 'circle') or entity.get('curve_spans') or entity.get('linked_geometry_id'):
        return None
    exact = segment_reference(entities, index, segment)
    if exact is None:
        return None
    kind, refs = exact
    length = 3 if kind == 'arc' else 2
    if len(refs) != length or len(set(refs)) != length:
        return None
    if kind != 'line':
        segment = 0
    return ReviewCurve(index, segment, kind, tuple(refs))


def _straight(curve, state):
    a, b = (np.asarray(state.points[name]) for name in curve.refs)
    axis = b-a
    length = _length(axis)
    if length <= MIN_CONTACT:
        raise ValueError('A zero-length segment cannot be reviewed.')
    return a, b, axis/length, length


def _round(curve, state):
    if curve.kind == 'circle':
        center, radius = state.points[curve.refs[0]], state.radii[curve.refs[1]]
    else:
        center, radius = arc_center_radius(*(state.points[name] for name in curve.refs))
    if not math.isfinite(radius) or radius <= MIN_CONTACT:
        raise ValueError('A collapsed circular curve cannot be reviewed.')
    return np.asarray(center), float(radius)


def _arc_covers(curve, state, point):
    if curve.kind == 'circle':
        return True
    return arc_span_penalty(point, *(state.points[name] for name in curve.refs)) <= 2.e-6


def _contacts_near_midpoints(state, chosen_points, lines, distance):
    for name in chosen_points:
        p = state.points[name]
        nearby = []
        for line in lines:
            if name in line.refs:
                continue
            a, b, _, size = _straight(line, state)
            error = _length(p-(a+b)*.5)
            if error <= min(distance, .025*size):
                nearby.append((line, error))
        if len(nearby) == 1:  # no guessing between near-overlaid segments
            line, error = nearby[0]
            yield Proposal(TOUCH, 'midpoint', (name, line.refs), (line,), (name,), error)


def _point_on_lines(state, chosen_points, lines, distance, midpoints):
    for name in chosen_points:
        p = state.points[name]
        matches = []
        for line in lines:
            if name in line.refs or name in midpoints:
                continue
            a, _, direction, span = _straight(line, state)
            delta = p-a
            t = float(np.dot(delta, direction))/span
            error = abs(_cross(direction, delta))
            if .06 < t < .94 and error <= min(distance, .025*span):
                matches.append((line, error))
        if len(matches) == 1:
            line, error = matches[0]
            yield Proposal(TOUCH, 'point_on_line', (name, line.refs), (line,), (name,), error)


def _point_on_rounds(state, chosen_points, rounds, distance, excluded):
    for name in chosen_points:
        if name in excluded:
            continue
        p = state.points[name]
        candidates = []
        for curve in rounds:
            if name in curve.named_points:
                continue
            center, radius = _round(curve, state)
            radial = p-center
            length = _length(radial)
            error = abs(length-radius)
            if (length > MIN_CONTACT and error <= min(distance, .025*radius)
                    and _arc_covers(curve, state, center+radial*(radius/length))):
                candidates.append((curve, error))
        if len(candidates) == 1:
            curve, error = candidates[0]
            yield Proposal(TOUCH, 'point_on_'+curve.kind, (name, curve.refs), (curve,), (name,), error)


def _coincidences(state, chosen, endpoints, curves, distance):
    # Only explicit points and curve endpoints count; an arc's through
    # point is not inferred as a corner or welded to another curve.
    adjacent = {frozenset(c.ends) for c in curves if c.ends}
    memberships = {name: set() for name in endpoints}
    for curve in curves:
        for name in curve.ends:
            memberships[name].add(curve.index)
    options = {name: [] for name in set(chosen).union(endpoints)}
    for first, second in combinations(sorted(options), 2):
        if (frozenset((first, second)) in adjacent
                or (first in memberships and second in memberships and memberships[first].intersection(memberships[second]))):
            continue
        error = _length(state.points[first] - state.points[second])
        if error <= distance:
            options[first].append((second,error))
            options[second].append((first,error))
    for a, near in sorted(options.items()):
        if len(near) != 1:
            continue
        b, error = near[0]
        if a < b and len(options[b]) == 1:
            nearby_curves = tuple(c for c in curves if a in c.ends or b in c.ends)
            yield Proposal(TOUCH, 'coincident', (a,b), nearby_curves, (a,b), error)


def _line_contact(line, curve, state, distance):
    a, b, u, span = _straight(line, state)
    center, radius = _round(curve, state)
    along = float(np.dot(center-a, u))
    contact = a+along*u
    error = abs(_length(contact-center)-radius)
    side = 1 if _cross(u,center-a)>0. else -1
    if error > min(distance, .025*radius) or not _arc_covers(curve, state, contact):
        return None
    if curve.kind == 'arc':
        # Promote a real finite arc endpoint when it lies on the selected
        # segment and agrees with the tangent contact, not on its extension.
        endpoints = [name for name in curve.ends
                     if _length(state.points[name] - contact) <= distance
                     and MIN_CONTACT <= float(np.dot(state.points[name]-a,u)) <= span-MIN_CONTACT
                     and name not in line.refs]
        if len(endpoints) == 1:
            name, = endpoints
            return Proposal(TOUCH, 'tangent_line_arc', (line.refs, curve.refs, name),
                            (line,curve), (name,), error, contact_side=side)
        if endpoints:
            return None
    # Generic support tangency is suggested only when the contact is well
    # inside the finite segment. The post-solve check enforces this again.
    if not .03*span < along < .97*span:
        return None
    return Proposal(TOUCH, 'tangent_line_'+curve.kind, (line.refs,curve.refs),
                    (line,curve), error=error, contact_side=side)


def _round_contact(first, second, state, distance):
    a, ra = _round(first,state)
    b, rb = _round(second,state)
    delta = b-a
    d = _length(delta)
    if d <= max(distance, MIN_CONTACT):
        return None
    gap_out, gap_in = abs(d-ra-rb), abs(d-abs(ra-rb))
    error = min(gap_out,gap_in)
    if error > min(distance, .025*min(ra,rb)):
        return None
    exterior = gap_out < gap_in
    name = 'tangent_circles_external' if exterior else 'tangent_circles_internal'
    contact = a + delta/d * ra * (1 if exterior or ra >= rb else -1)
    if _arc_covers(first,state,contact) and _arc_covers(second,state,contact):
        return Proposal(TOUCH,name,(first.refs,second.refs),(first,second),error=error,
                        contact_side=0 if exterior else (1 if ra>rb else -1))


def _angle_pairs(state, lines, distance, angle):
    threshold = math.sin(math.radians(angle))
    for line in lines:
        _, _, direction, _ = _straight(line,state)
        axis = int(abs(direction[1]) > abs(direction[0]))
        error = abs(direction[1-axis])
        if error <= threshold:
            yield Proposal(DIRECTION,('horizontal','vertical')[axis],(line.refs,),
                           (line,),error=math.degrees(math.asin(min(error,1.))),unit='angle')
    for first,second in combinations(lines,2):
        if first.index == second.index:
            continue
        a, _, u, length_a = _straight(first,state)
        b, end, v, length_b = _straight(second,state)
        sine = abs(_cross(u,v))
        cosine = abs(float(np.dot(u,v)))
        if sine <= threshold:
            straddle = max(abs(_cross(u,b-a)),abs(_cross(u,end-a)))
            if straddle <= min(distance, .025*min(length_a,length_b)):
                yield Proposal(DIRECTION,'collinear',(first.refs,second.refs),(first,second),error=straddle)
            elif min(abs(u[0]),abs(u[1]),abs(v[0]),abs(v[1])) > threshold:
                yield Proposal(DIRECTION,'parallel',(first.refs,second.refs),(first,second),
                               error=math.degrees(math.asin(min(1.,sine))),unit='angle')
        elif cosine <= threshold and min(abs(u[0]),abs(u[1]),abs(v[0]),abs(v[1])) > threshold:
            yield Proposal(DIRECTION,'perpendicular',(first.refs,second.refs),(first,second),
                           error=math.degrees(math.asin(min(1.,cosine))),unit='angle')


def _point_alignment(state,points,lines,distance,angle):
    seen = {frozenset(line.refs) for line in lines}
    threshold = math.sin(math.radians(angle))
    per_point = {}
    packets = []
    for a,b in combinations(points,2):
        if frozenset((a,b)) in seen:
            continue
        delta = state.points[b]-state.points[a]
        span = _length(delta)
        if span <= distance*2.:
            continue
        dominant = int(abs(delta[1])>abs(delta[0]))
        offset = abs(delta[1-dominant])
        if offset <= min(distance,span*threshold):
            kind = ('horizontal','vertical')[dominant]
            packet = Proposal(DIRECTION,kind,((a,b),),points=(a,b),error=float(offset))
            packets.append(packet)
            for tag in (a,b):
                per_point[tag,kind] = per_point.get((tag,kind),0)+1
    return (p for p in packets if all(per_point[name,p.kind]==1 for name in p.points))


def _origin_match(state,points,curves,distance):
    # Origin is a single explicit plane reference. Do not select among
    # several nearly coincident points on behalf of the user.
    near = [(name,_length(state.points[name])) for name in points
            if _length(state.points[name]) <= distance]
    if len(near)==1:
        name,deviation = near[0]
        sources = tuple(curve for curve in curves if name in curve.named_points)
        return Proposal(TOUCH,'coincident_origin',(name,),sources,(name,),deviation)
    return None


def _size_and_center_pairs(state,lines,rounds,distance):
    for first,second in combinations(lines,2):
        a,b = (_straight(curve,state)[3] for curve in (first,second))
        error = abs(a-b)
        if first.index != second.index and error <= min(distance,.025*min(a,b)):
            yield Proposal(EQUALITY,'equal_length',(first.refs,second.refs),(first,second),error=error)
    for first,second in combinations(rounds,2):
        first,second = sorted((first,second),key=lambda curve:curve.kind)
        a,ra = _round(first,state)
        b,rb = _round(second,state)
        pos_error, size_error = _length(b-a), abs(ra-rb)
        local_limit = min(distance,.025*min(ra,rb))
        if pos_error <= local_limit and size_error <= local_limit and first.kind == second.kind == 'circle':
            continue  # do not propose duplicate closed curves
        suffix = '_' + first.kind + '_' + second.kind if first.kind == 'arc' else ''
        refs,pair = (first.refs,second.refs),(first,second)
        if pos_error <= local_limit:
            yield Proposal(CENTER,'concentric'+suffix,refs,pair,error=pos_error)
        if size_error <= local_limit:
            yield Proposal(EQUALITY,'equal_radius'+suffix,refs,pair,error=size_error)


def _measured_sizes(state, curves):
    for curve in curves:
        if curve.kind == 'line':
            a,b,u,size = _straight(curve,state)
            marker = (a+b)*.5 + np.array([-u[1],u[0]])*max(.5,.12*size)
            yield Proposal(DIMENSION,'distance',curve.refs,(curve,),value=size,placement=tuple(map(float,marker)))
        else:
            c,r = _round(curve,state)
            marker = c + r*np.array([1.25,.72])
            name, value = ('diameter',2*r) if curve.kind == 'circle' else ('arc_radius',r)
            yield Proposal(DIMENSION,name,(curve.refs,),(curve,),value=value,placement=tuple(map(float,marker)))


def _measured_angles_and_gaps(state,lines,rounds,selected):
    """Offer true dimensions at the solved value, not inferred directions."""
    from UI.model.sketch_dimensions import dimension_from_selection

    for first,second in combinations(lines,2):
        if first.index == second.index:
            continue
        _,_,u,_ = _straight(first,state)
        _,_,v,_ = _straight(second,state)
        angle = math.degrees(math.atan2(_cross(u,v),float(np.dot(u,v))))
        if .25 < abs(angle) < 179.75:
            yield Proposal(ANGLES_AND_GAPS,'angle',(first.refs,second.refs),(first,second),
                           unit='angle',value=angle)
        elif abs(_cross(u,v)) <= 1.e-7:
            # The normal distance does not declare or infer a new angular relation.
            item = dimension_from_selection('auto',(('line',first.refs),('line',second.refs)),state)
            if item and item['kind']=='parallel_line_distance':
                yield Proposal(ANGLES_AND_GAPS,item['kind'],tuple(tuple(ref) for ref in item['entities']),
                               (first,second),value=item['value'])
    for line in lines:
        for name in selected:
            if name in line.refs:
                continue
            item = dimension_from_selection('auto',(('line',line.refs),('point',(name,))),state)
            if item and item['kind']=='point_line_distance':
                yield Proposal(ANGLES_AND_GAPS,item['kind'],(tuple(item['entities'][0]),item['entities'][1]),
                               (line,),(name,),value=item['value'])
    for curve in rounds:
        if curve.kind == 'arc':
            center,radius = _round(curve,state)
            marker = center+radius*np.array([1.18,.68])
            yield Proposal(ANGLES_AND_GAPS,'arc_sweep',(curve.refs,),(curve,),unit='angle',
                           value=float(arc_sweep_degrees([state.points[name] for name in curve.refs])),
                           placement=tuple(map(float,marker)))
    for first,second in combinations((curve for curve in rounds if curve.kind=='circle'),2):
        a,ra = _round(first,state)
        b,rb = _round(second,state)
        if _length(b-a) <= 1.e-7 and abs(ra-rb)>1.e-6:
            inner,outer = (first,second) if ra<rb else (second,first)
            yield Proposal(ANGLES_AND_GAPS,'radial_gap',(inner.refs,outer.refs),(inner,outer),value=abs(ra-rb))



def _mirror_items(state,axis,curves,points,distance):
    """Infer mirror mates only about the reviewed, explicitly selected axis."""
    center,_,u,_ = _straight(axis,state)
    normal = np.array([-u[1],u[0]])

    def reflect(p):
        return p-2.*np.dot(p-center,normal)*normal

    def opposite(a,b):
        offsets = [float(np.dot(p-center,normal)) for p in (a,b)]
        return offsets[0]*offsets[1] < 0 and min(map(abs,offsets))>distance

    def center_of(curve):
        if curve.kind=='line':
            a,b,_,_ = _straight(curve,state)
            return (a+b)*.5
        return _round(curve,state)[0]

    options = []
    for a,b in combinations(sorted(set(points)-set(axis.refs)),2):
        p,q = (state.points[n] for n in (a,b))
        if opposite(p,q):
            error = _length(reflect(p)-q)
            if error <= distance:
                options.append((('point',a),('point',b),Proposal(
                    SYMMETRY,'symmetric',(a,b,axis.refs),(axis,),(a,b),
                    error=error,reference_points=axis.refs)))
    usable = [curve for curve in curves if curve.kind in ('line','circle') and curve.index!=axis.index
              and not set(curve.named_points)&set(axis.refs)]
    for a,b in combinations(usable,2):
        if a.kind!=b.kind or a.index==b.index or not opposite(center_of(a),center_of(b)):
            continue
        if a.kind=='line':
            p,q,*_ = _straight(a,state)
            r,s,*_ = _straight(b,state)
            rp,rq = reflect(p),reflect(q)
            direct = max(_length(rp-r),_length(rq-s))
            reverse = max(_length(rp-s),_length(rq-r))
            if min(direct,reverse)>distance or max(direct,reverse)<=distance:
                continue
            refs_b = b.refs if direct<reverse else tuple(reversed(b.refs))
            error = min(direct,reverse)
        else:
            p,ra = _round(a,state)
            q,rb = _round(b,state)
            error = max(_length(reflect(p)-q),abs(ra-rb))
            if error>distance:
                continue
            refs_b = b.refs
        proposal = Proposal(SYMMETRY,'symmetric_'+a.kind,(a.refs,refs_b,axis.refs),(axis,a,b),
                            error=error,reference_points=axis.refs)
        options.append((('curve',a.index,a.segment),('curve',b.index,b.segment),proposal))
    counts = {}
    for a,b,*_ in options:
        counts[a] = counts.get(a,0)+1
        counts[b] = counts.get(b,0)+1
    return (unit for a,b,unit in options if counts[a]==counts[b]==1)



def _datum_sizes(state, datum, names):
    if datum not in state.points:
        return
    origin = state.points[datum]
    others = sorted(set(names)-{datum},key=lambda p:(_length(state.points[p]-origin),p))
    for i, name in enumerate(others):
        destination = state.points[name]
        for axis,kind in enumerate(('horizontal_distance','vertical_distance')):
            value = float(destination[axis]-origin[axis])
            if abs(value) <= 1.e-6:
                continue
            at = (destination+origin)*.5
            at[1-axis] += (1 if axis == 0 else -1)*(max(.5,.18*abs(value))+.35*i)
            yield Proposal(DATUM,kind,(datum,name),points=(datum,name),value=value,placement=tuple(map(float,at)))


def _usable_curves(state, candidates):
    exact = []
    for curve in sorted(set(candidates)):
        try:
            if curve.kind == 'line':
                _straight(curve,state)
            else:
                _round(curve,state)
        except (ValueError, KeyError, np.linalg.LinAlgError):
            continue
        exact.append(curve)
        if len(exact) >= MAX_CURVES:
            break
    return tuple(exact)


def propose_relations(state, curves, selected_points, *, families=GEOMETRIC_FAMILIES, datum=None,
                      distance=DISTANCE_LIMIT, angle=ANGLE_LIMIT, axis=None):
    """Offer bounded, deterministic relations, without touching the model."""
    if (not .001 <= distance <= .5 or not .1 <= angle <= 5.
            or set(families) - set(CATEGORY_ORDER) or state.status == 'conflict'):
        raise ValueError('Automatic review needs a solved sketch and valid tolerances.')
    curves = _usable_curves(state, curves)
    points = tuple(sorted(set(selected_points)&state.points.keys()))[:MAX_POINTS]
    ends = set(name for curve in curves for name in curve.ends)
    names = set(points).union(name for curve in curves for name in curve.named_points)
    if datum is not None and datum not in names:
        raise ValueError('Select the datum from the reviewed sketch points.')
    lines = [curve for curve in curves if curve.kind == 'line']
    if axis is not None and axis not in lines:
        raise ValueError('Choose a visible reviewed line for the symmetry axis.')
    rounds = [curve for curve in curves if curve.kind != 'line']
    generated = []
    if TOUCH in families:
        joined = list(_coincidences(state,points,ends,curves,distance))
        active_points = set(points)-{name for joint in joined for name in joint.points}
        midpoint = list(_contacts_near_midpoints(state,sorted(active_points),lines,distance))
        mid_points = {p.points[0] for p in midpoint}
        on_lines = list(_point_on_lines(state,sorted(active_points),lines,distance,mid_points))
        on_rounds = list(_point_on_rounds(state,sorted(active_points),rounds,distance,mid_points))
        line_names,round_names = ({item.points[0] for item in group} for group in (on_lines,on_rounds))
        generated.extend((item for item in (*on_lines,*on_rounds) if item.points[0] not in line_names&round_names))
        generated.extend(joined+midpoint)
        generated.append(_origin_match(state,points,curves,distance))
        generated.extend(_line_contact(line,curve,state,distance) for line in lines for curve in rounds)
        generated.extend(_round_contact(a,b,state,distance) for a,b in combinations(rounds,2))
    if DIRECTION in families:
        generated.extend(_angle_pairs(state,lines,distance,angle))
        generated.extend(_point_alignment(state,points,lines,distance,angle))
    if EQUALITY in families or CENTER in families:
        generated.extend(item for item in _size_and_center_pairs(state,lines,rounds,distance)
                         if item.category in families)
    if DIMENSION in families:
        generated.extend(_measured_sizes(state,curves))
    if ANGLES_AND_GAPS in families:
        generated.extend(_measured_angles_and_gaps(state,lines,rounds,points))
    if DATUM in families and datum is not None:
        generated.extend(_datum_sizes(state,datum,tuple(sorted(names))[:MAX_POINTS]))
    if SYMMETRY in families and axis is not None:
        generated.extend(_mirror_items(state,axis,curves,points,distance))
    unique = {item.stable_key:item for item in generated if item is not None}
    def order(item):
        normalized = item.error/(angle if item.unit == 'angle' else distance)
        return CATEGORY_ORDER[item.category], normalized, item.kind, repr(item.operands)
    ordered = sorted(unique.values(), key=order)
    return tuple(item for family in CATEGORY_ORDER
                 for item in [entry for entry in ordered if entry.category == family][:MAX_PER_FAMILY])


def stable_curve_change(curve,before,after,tolerance):
    """Bound the actual native curve, not only its editable control points."""
    try:
        if curve.kind == 'line':
            _,_,a,span_a = _straight(curve,before)
            _,_,b,span_b = _straight(curve,after)
            return float(np.dot(a,b))>0. and abs(span_a-span_b)<=2*tolerance
        a,ra = _round(curve,before)
        b,rb = _round(curve,after)
        if _length(b-a)>tolerance or abs(ra-rb)>tolerance:
            return False
        if curve.kind == 'arc':
            def chord_side(state):
                p,q,m = (state.points[name] for name in curve.refs)
                return _cross(q-p,m-p)
            return chord_side(before)*chord_side(after)>0.
        return True
    except (ValueError, KeyError, np.linalg.LinAlgError):
        return False


def contact_still_finite(proposal,state):
    """Refuse the other branch or a contact that escaped a finite curve."""
    if proposal.kind in ('tangent_line_circle','tangent_line_arc'):
        line,target = proposal.curves
        a,_,u,span = _straight(line,state)
        center,r = _round(target,state)
        along = float(np.dot(center-a,u))
        p = a+along*u
        if (not MIN_CONTACT < along < span-MIN_CONTACT or not _arc_covers(target,state,p)
                or proposal.contact_side*_cross(u,center-a) < -MIN_CONTACT):
            return False
        if proposal.points:
            return _length(state.points[proposal.points[0]]-p) <= 2.e-6
    elif proposal.kind in ('tangent_circles_external','tangent_circles_internal'):
        first,second = proposal.curves
        a,ra = _round(first,state); b,rb = _round(second,state)
        d = _length(b-a)
        if d <= MIN_CONTACT or proposal.contact_side*(ra-rb) < -MIN_CONTACT:
            return False
        direction = 1 if proposal.kind.endswith('external') or ra >= rb else -1
        p = a+(b-a)/d*ra*direction
        return _arc_covers(first,state,p) and _arc_covers(second,state,p)
    elif proposal.kind == 'point_on_line':
        a,_,u,span = _straight(proposal.curves[0],state)
        along = float(np.dot(state.points[proposal.points[0]]-a,u))
        return MIN_CONTACT < along < span-MIN_CONTACT
    return True

"""Editable tensor-topology operations on a certified shared-volume Form Box."""
from copy import deepcopy
from dataclasses import dataclass, replace
from bisect import bisect_right
import math

import numpy as np
from scipy.interpolate import BSpline

from UI.model.form_box import FORM_BOX_AXIS_KNOTS,FACE_AXES,FACE_AXIS_SIGNS
from UI.model.form_plane import DEGREE,MAX_SPANS,MIN_KNOT_GAP,_greville,_knots
from UI.model.form_shared_box import (
    SHARED_VOLUME_CAGE,SHARED_EXTENDED_CAGE,shared_box_chart,shared_box_volume,insert_shared_volume_knot,_face_knots,
    shared_box_edge_loop,shared_box_selection,shared_face_indices,SHARED_CREASE_CAGE,SHARED_PARALLEL_CREASES,
    SHARED_CROSSED_CREASES, SHARED_LOCAL_CREASE_KEYS,shared_crease_records,
)


def _with_net(args,knots,points):
    result=deepcopy(args)
    result['spans']=[len(k)-2*DEGREE-1 for k in knots]
    result[FORM_BOX_AXIS_KNOTS]=[list(k[4:-4]) for k in knots]
    z,y,x=np.meshgrid(*(_greville(k) for k in knots[::-1]),indexing='ij')
    result[SHARED_VOLUME_CAGE]=((points-np.stack((x,y,z),axis=-1))*
                                np.asarray(result['size'])).reshape(-1,3).tolist()
    shared_box_chart(result)
    return result


def simple_shared_station(args,axis,at):
    """Refine the cage by inserting an averaged editable offset row.

    This deliberately is not an exact Boehm insertion: the shape can
    change while the global injectivity and shared-face certificate remain.
    A straight unedited reference box is reproduced exactly.
    """
    chart=shared_box_chart(args)
    if (type(axis) is not int or not 0<=axis<3 or type(at) not in (int,float)
            or not math.isfinite(at)):
        raise ValueError('Choose a shared Form Box axis and internal knot.')
    previous=chart.knots[axis]
    if (chart.spans[axis]>=MAX_SPANS or not MIN_KNOT_GAP<at<1.-MIN_KNOT_GAP
            or min(abs(at-value) for value in previous)<=MIN_KNOT_GAP):
        raise ValueError('Choose an internal shared knot apart from all existing stations.')
    indices=bisect_right(previous,at)
    knots=list(chart.knots)
    knots[axis]=(*previous[:indices],at,*previous[indices:])
    # Simple insertion retains authored offset values instead of applying
    # Boehm weights to all affected controls. Insert the average of two
    # adjacent offsets and attach the resulting offset sequence to the
    # new Greville reference net. The unedited reference remains affine.
    rows=np.moveaxis(chart.offsets,2-axis,2)
    index=max(1,min(rows.shape[2]-1,indices-DEGREE))
    new_offset=(rows[:,:,index-1]+rows[:,:,index])*.5
    refined=np.concatenate((rows[:,:,:index],new_offset[:,:,None,:],rows[:,:,index:]),axis=2)
    z,y,x=np.meshgrid(*(_greville(k) for k in knots[::-1]),indexing='ij')
    points=np.stack((x,y,z),axis=-1)+np.moveaxis(refined,2,2-axis)
    return _with_net(args,knots,points)


def _shared_ring_section(ring):
    axis, = [index for index in range(3) if len({pole[index] for pole in ring}) == 1]
    return axis, ring[0][axis]


def shared_loop_insertion_station(chart, side, row, col, mode, direction, *, fraction=None):
    """Choose a free global knot between the clicked ring and its neighbor."""
    if type(direction) is not int or direction not in (-1, 1):
        raise ValueError('Choose a direction relative to the selected cage loop.')
    ring = shared_box_edge_loop(chart, side, row, col, mode)
    transverse, current = _shared_ring_section(ring)
    axis = 2 - transverse
    knots = chart.knots[axis]
    controls = _greville(knots)
    neighbor = current + direction
    if not 0 <= neighbor < len(controls):
        raise ValueError('There is no neighboring cage loop in this direction.')
    if chart.spans[axis] >= MAX_SPANS:
        raise ValueError('The selected cage direction cannot take another span.')
    lower, upper = sorted((controls[current], controls[neighbor]))
    if fraction is not None:
        if type(fraction) not in (int, float) or not math.isfinite(fraction) or not 0. < fraction < 1.:
            raise ValueError('Enter an insertion location strictly between 0% and 100%.')
        start, stop = controls[current], controls[neighbor]
        station = float(start + fraction * (stop - start))
        if (min(abs(station - value) for value in knots) <= MIN_KNOT_GAP
                or min(station - lower, upper - station) <= MIN_KNOT_GAP):
            raise ValueError('The requested location is too close to an existing knot or row.')
        return axis, station, lower, upper
    interior = sorted({float(value) for value in knots if lower < value < upper})
    bounds = [lower, *interior, upper]
    gaps = [(right - left, left, right) for left, right in zip(bounds, bounds[1:])]
    width, left, right = max(gaps, key=lambda gap: (gap[0], -gap[1]))
    station = float((left + right) * .5)
    if (width <= 2 * MIN_KNOT_GAP or not MIN_KNOT_GAP < station < 1. - MIN_KNOT_GAP
            or min(abs(station - value) for value in knots) <= MIN_KNOT_GAP):
        raise ValueError('No new shared knot fits between those cage loops.')
    return axis, station, lower, upper


@dataclass(frozen=True)
class SharedLoopInsertion:
    axis: int
    stations: tuple
    parameters: dict
    anchor: tuple
    preview_rings: tuple


def plan_shared_loop_insertion(args, side, row, col, mode, directions, *, exact, fraction=None):
    """Plan all knots against the original cage; return a certified atomic draft."""
    if type(exact) is not bool:
        raise ValueError('Choose Exact or Simple insertion.')
    if directions not in ((-1,), (1,), (-1, 1)):
        raise ValueError('Choose one side or both sides of the selected cage loop.')
    chart = shared_box_chart(args)
    brackets = tuple(shared_loop_insertion_station(chart, side, row, col, mode, direction, fraction=fraction)
                     for direction in directions)
    axis = brackets[0][0]
    stations = tuple(station for _, station, _, _ in brackets)
    if chart.spans[axis] + len(stations) > MAX_SPANS:
        raise ValueError('The selected cage direction cannot take another span.')
    if len(stations) == 2 and stations[1] - stations[0] <= MIN_KNOT_GAP:
        raise ValueError('The requested insertion locations are too close to each other.')
    builder = insert_shared_volume_knot if exact else simple_shared_station
    result = args
    for station in stations:
        result = builder(result, axis, station)
    refined = shared_box_chart(result)
    controls = _greville(refined.knots[axis])
    lattice = list(shared_face_indices(chart, side)[row][col])
    transverse = 2 - axis
    original_parameter = _greville(chart.knots[axis])[lattice[transverse]]
    reverse_indices = {key: (j, i) for j, values in enumerate(shared_face_indices(refined, side))
                       for i, key in enumerate(values)}

    def anchor_for(new_index):
        lattice[transverse] = new_index
        return reverse_indices[tuple(lattice)]

    anchors, previews, used = [], [], set()
    scale, offset = np.asarray(refined.size), np.asarray(refined.origin)
    for _, station, lower, upper in brackets:
        candidates = [i for i, t in enumerate(controls) if lower < t < upper and i not in used]
        if not candidates:
            raise ValueError('No new cage loop fits inside the selected span.')
        new_index = min(candidates, key=lambda i: (abs(controls[i] - station), i))
        used.add(new_index)
        anchor = anchor_for(new_index)
        anchors.append(anchor)
        ring = shared_box_edge_loop(refined, side, *anchor, mode)
        previews.append(tuple(tuple(refined.points[key] * scale + offset) for key in ring))
    if len(stations) == 1:
        anchor = anchors[0]
    else:
        between = [i for i, t in enumerate(controls) if stations[0] < t < stations[1] and i not in used]
        any_unused = [i for i in range(len(controls)) if i not in used]
        indices = between or any_unused
        index = min(indices, key=lambda i: (abs(controls[i] - original_parameter), i))
        anchor = anchor_for(index)
        shared_box_edge_loop(refined, side, *anchor, mode)
    return SharedLoopInsertion(axis, stations, result, anchor, tuple(previews))


def insert_shared_loop_station(args, side, row, col, mode, direction, *, exact):
    plan = plan_shared_loop_insertion(args, side, row, col, mode, (direction,), exact=exact)
    return plan.parameters, plan.anchor


def _crease_hinge(knots, axis, at, strength):
    """Polynomial X/Y/Z reference envelope, zero before the chosen section."""
    z,y,x=np.meshgrid(*(_greville(k) for k in knots[::-1]),indexing='ij')
    coords=(x,y,z)
    bend=strength*np.maximum(0.,coords[axis]-at)
    zeros=np.zeros_like(bend)
    return np.stack(tuple(zeros if i==axis else bend*(value-.5)
                          for i,value in enumerate(coords)),axis=-1)


def shared_loop_crease_location(chart, side, row, col, mode):
    ring=shared_box_edge_loop(chart,side,row,col,mode)
    transverse,station=_shared_ring_section(ring)
    axis=2-transverse
    controls=_greville(chart.knots[axis])
    if not 0<station<len(controls)-1:
        raise ValueError('Choose an interior cage loop for Crease.')
    value=float(controls[station])
    knots=chart.knots[axis]
    exact=next((knot for knot in knots[DEGREE+1:-DEGREE-1] if abs(knot-value)<=1.e-14),None)
    if exact is not None:
        value=exact
    missing=DEGREE-knots.count(value)
    if (missing<=0 or chart.spans[axis]+missing>MAX_SPANS
            or any(0.<abs(knot-value)<=MIN_KNOT_GAP for knot in knots)):
        raise ValueError('This cage section cannot take one cubic crease.')
    return axis,value


def _save_shared_crease_records(args, records):
    result = {key:value for key,value in args.items()
              if key not in (SHARED_CREASE_CAGE, SHARED_PARALLEL_CREASES, SHARED_CROSSED_CREASES)}
    if len(records) == 1:
        result[SHARED_CREASE_CAGE] = dict(records[0])
    elif len(records) == 2:
        marker = SHARED_PARALLEL_CREASES if records[0]['axis'] == records[1]['axis'] else SHARED_CROSSED_CREASES
        result[marker] = [dict(record) for record in sorted(records,key=lambda record:(record['axis'],record['at']))]
    return result


def crease_shared_loop(args,side,row,col,mode,strength):
    """Create a sharp closed section on the four intersecting native faces."""
    records = shared_crease_records(args)
    if len(records) >= 2 or any(key in args for key in (SHARED_EXTENDED_CAGE, *SHARED_LOCAL_CREASE_KEYS)):
        raise ValueError('A shared Form Box can have at most two creases and no extension.')
    if type(strength) not in (int,float) or not math.isfinite(strength) or not .001<=abs(strength)<=.35:
        raise ValueError('Enter a nonzero signed crease strength up to 35%.')
    chart=shared_box_chart(args)
    axis,at=shared_loop_crease_location(chart,side,row,col,mode)
    vector=chart.knots[axis]
    multiplicity=vector.count(at)
    transverse=2-axis
    rows=np.moveaxis(chart.points,transverse,0)
    spline=BSpline(vector,rows,DEGREE,extrapolate=False).insert_knot(at,DEGREE-multiplicity)
    knots=list(chart.knots)
    knots[axis]=tuple(map(float,spline.t))
    points=np.moveaxis(spline.c,0,transverse)
    record = {'axis':axis,'at':at,'strength':float(strength),'original_multiplicity':multiplicity}
    result = _save_shared_crease_records(args, (*records, record))
    return _with_net(result,knots,points+_crease_hinge(knots,axis,at,strength))


def shared_crease_anchor(original, amended, side, row, col, mode):
    """Keep the original directional edge and select the native C0 station."""
    added = [record for record in shared_crease_records(amended) if record not in shared_crease_records(original)]
    if len(added) != 1:
        raise ValueError('Cannot identify the newly creased cage loop.')
    return shared_crease_anchor_for_record(original,amended,side,row,col,mode,added[0])


def shared_crease_anchor_for_record(original,amended,side,row,col,mode,record):
    before,after=shared_box_chart(original),shared_box_chart(amended)
    axis,at=record['axis'],record['at']
    stations=_greville(after.knots[axis])
    matches=[i for i,value in enumerate(stations) if abs(value-at)<=1.e-14]
    if len(matches)!=1:
        raise ValueError('Cannot identify the exact creased cage loop.')
    lattice=list(shared_face_indices(before,side)[row][col])
    lattice[2-axis]=matches[0]
    anchor=next((j,i) for j,values in enumerate(shared_face_indices(after,side))
                for i,key in enumerate(values) if key==tuple(lattice))
    shared_box_edge_loop(after,side,*anchor,mode)
    return anchor


def uncrease_shared_loop(args, *, axis=None, at=None):
    """Remove one recorded hinge and prove the remaining spline is exact."""
    records = shared_crease_records(args)
    if not records:
        raise ValueError('This Form Box has no shared crease to remove.')
    if axis is None and at is None and len(records) == 1:
        record, = records
    else:
        choices = [record for record in records if record['axis'] == axis and record['at'] == at]
        if len(choices) != 1:
            raise ValueError('Select one recorded crease loop to remove.')
        record = choices[0]
    chart=shared_box_chart(args)
    axis,at=record['axis'],record['at']
    transverse=2-axis
    original=record['original_multiplicity']
    vector=chart.knots[axis]
    at_index=vector.index(at)
    repeats=DEGREE-original
    reduced=(*vector[:at_index],*vector[at_index+repeats:])
    controls=len(reduced)-DEGREE-1
    matrix=BSpline(reduced,np.eye(controls),DEGREE,extrapolate=False).insert_knot(at,repeats).c
    fail='Uncrease cannot keep the later cage edits exactly; undo those edits first.'
    if not np.all(np.isfinite(matrix)) or np.linalg.cond(matrix)>1.e5:
        raise ValueError(fail)
    retained=chart.points-_crease_hinge(chart.knots,axis,at,record['strength'])
    rows=np.moveaxis(retained,transverse,0)
    target=rows.reshape(rows.shape[0],-1)
    restored,_,rank,_=np.linalg.lstsq(matrix,target,rcond=1.e-12)
    replayed=(matrix@restored).reshape(rows.shape)
    if (rank!=controls or not np.all(np.isfinite(restored))
            or np.max(np.abs(replayed-rows)*np.asarray(chart.size))>1.e-8):
        raise ValueError(fail)
    points=np.moveaxis(restored.reshape((controls,*rows.shape[1:])),0,transverse)
    knots=list(chart.knots)
    knots[axis]=reduced
    params=_save_shared_crease_records(args, tuple(other for other in records if other != record))
    result=_with_net(params,knots,points)
    amended=shared_box_chart(result)
    if not math.isclose(shared_box_volume(replace(chart,points=retained)),shared_box_volume(amended),
                        rel_tol=1.e-10,abs_tol=1.e-8):
        raise ValueError(fail)
    if all(tuple(_knots(n))==knot for n,knot in zip(amended.spans,amended.knots,strict=True)):
        result.pop(FORM_BOX_AXIS_KNOTS)
    return result


def uncreased_loop_anchor(original, amended, side, row, col, mode):
    """Rebind the active crease selection to its closest remaining interior row."""
    if mode not in ('u_loop','v_loop'):
        return None
    removed = [record for record in shared_crease_records(original) if record not in shared_crease_records(amended)]
    if len(removed) != 1:
        return None
    record = removed[0]
    before,after=shared_box_chart(original),shared_box_chart(amended)
    try:
        ring=shared_box_edge_loop(before,side,row,col,mode)
    except ValueError:
        return None  # An unrelated invalid selection must not block removal.
    transverse,station=_shared_ring_section(ring)
    at=record['at']
    if 2-transverse!=record['axis'] or abs(_greville(before.knots[2-transverse])[station]-at)>1.e-14:
        return None
    locations=_greville(after.knots[2-transverse])
    index=min(range(1,len(locations)-1),key=lambda i:(abs(locations[i]-at),i))
    lattice=list(ring[0])
    lattice[transverse]=index
    anchor=next((j,i) for j,values in enumerate(shared_face_indices(after,side))
                for i,key in enumerate(values) if key==tuple(lattice))
    shared_box_edge_loop(after,side,*anchor,mode)
    return anchor


def remove_shared_station_exact(args,axis,at):
    """Inverse of exact cubic knot insertion, only when all poles agree."""
    chart=shared_box_chart(args)
    if (type(axis) is not int or not 0<=axis<3 or type(at) not in (int,float)
            or not math.isfinite(at)):
        raise ValueError('Choose a shared Form Box axis and internal knot.')
    old=chart.knots[axis]
    matches=[i for i in range(4,len(old)-4) if abs(old[i]-at)<1.e-7]
    if len(matches)!=1:
        raise ValueError('Choose one existing interior shared cage station.')
    index=matches[0]
    value=old[index]
    reduced=(*old[:index],*old[index+1:])
    n=len(reduced)-4
    # Insertion of unit basis coefficients constructs the exact linear
    # map from coarse poles to refined poles. Solve over every lattice
    # row and all coordinates, verify the reinserted physical coefficients.
    matrix=BSpline(reduced,np.eye(n),3,extrapolate=False).insert_knot(value).c
    if np.linalg.cond(matrix)>1.e5:
        raise ValueError('The selected shared station cannot be removed stably.')
    rows=np.moveaxis(chart.points,2-axis,0)
    target=rows.reshape(rows.shape[0],-1)
    restored=np.linalg.lstsq(matrix,target,rcond=1.e-12)[0]
    error=(matrix@restored-target).reshape(rows.shape)*np.asarray(chart.size)
    if np.max(np.abs(error))>1.e-8:
        raise ValueError('Removing this shared station would change the solid.')
    points=np.moveaxis(restored.reshape((n,*rows.shape[1:])),0,2-axis)
    knots=list(chart.knots);knots[axis]=reduced
    result=_with_net(args,knots,points)
    amended=shared_box_chart(result)
    if not math.isclose(shared_box_volume(amended),shared_box_volume(chart),rel_tol=1.e-10,abs_tol=1.e-8):
        raise ValueError('Removing this shared station would change the solid.')
    return result


def shared_loop_slide_target(chart, ring):
    """Return the XYZ axis and interior section of an already checked ring."""
    axis, station = _shared_ring_section(ring)
    if not 0 < station < chart.points.shape[axis] - 1:
        raise ValueError('Slide Edge needs an interior cage loop, not an outer boundary.')
    return 2 - axis, station


def shared_single_edge_slide_target(chart, side, row, col, mode):
    """Resolve the clicked edge and its same-face transverse neighbor direction."""
    if mode not in ('u_edge', 'v_edge'):
        raise ValueError('Choose one U or V cage edge to slide.')
    edge = shared_box_selection(chart, side, row, col, mode)
    first, last = edge
    axis = FACE_AXES[side][1 if mode == 'u_edge' else 0]
    transverse = 2 - axis
    station = first[transverse]
    if last[transverse] != station or not 0 < station < chart.points.shape[transverse] - 1:
        raise ValueError('Slide Edge needs an interior cage edge, not an outer boundary.')
    return axis, station, edge


def _slide_shared_poles(args, chart, poles, global_axis, station, fraction):
    if type(fraction) not in (int, float) or not math.isfinite(fraction) or not -.45 <= fraction <= .45:
        raise ValueError('Slide Edge needs a relative distance between −45% and 45%.')
    axis = 2 - global_axis
    if not fraction:
        return deepcopy(args)
    direction = 1 if fraction > 0 else -1
    points = chart.points.copy()
    for pole in poles:
        neighbor = list(pole)
        neighbor[axis] = station + direction
        adjacent = chart.points[tuple(neighbor)]
        points[pole] = chart.points[pole] + abs(fraction) * (adjacent - chart.points[pole])
    return _with_net(args, chart.knots, points)


def slide_shared_edge_loop(args, side, row, col, mode, fraction):
    """Interpolate matching perimeter poles; do not slide the interior slice."""
    chart = shared_box_chart(args)
    ring = shared_box_edge_loop(chart, side, row, col, mode)
    global_axis, station = shared_loop_slide_target(chart, ring)
    return _slide_shared_poles(args, chart, ring, global_axis, station, fraction)


def slide_shared_single_edge(args, side, row, col, mode, fraction):
    """Slide just the two selected shared poles without moving the surrounding loop."""
    chart = shared_box_chart(args)
    global_axis, station, edge = shared_single_edge_slide_target(chart, side, row, col, mode)
    return _slide_shared_poles(args, chart, edge, global_axis, station, fraction)


def slide_shared_volume_slice(args,axis,index,fraction):
    """Slide one internal control section toward its neighboring section."""
    chart=shared_box_chart(args)
    if (type(axis) is not int or not 0<=axis<3 or type(index) is not int
            or not 0<index<chart.spans[axis]+DEGREE-1):
        raise ValueError('Choose an internal shared control section, not a boundary.')
    if type(fraction) not in (int,float) or not -.45<=fraction<=.45:
        raise ValueError('Slide Edge needs a relative distance between −45% and 45%.')
    points=chart.points.copy()
    rows=np.moveaxis(points,2-axis,0)
    reference=index+(1 if fraction>=0. else -1)
    rows[index]=(1.-abs(fraction))*rows[index]+abs(fraction)*rows[reference]
    return _with_net(args,chart.knots,points)


def refine_shared_face_cell(args,side,row,col,at_u=None,at_v=None):
    """Refine both directions through one selected face control cell."""
    chart=shared_box_chart(args)
    if type(side) is not int or not 0<=side<6:
        raise ValueError('Choose a shared Form Box face.')
    face_knots=_face_knots(chart,side)
    parameters=[]
    for chosen,index,knots,axis,sign in zip((at_u,at_v),(col,row),face_knots,
                                            FACE_AXES[side],FACE_AXIS_SIGNS[side],strict=True):
        stations=_greville(knots)
        if type(index) is not int or not 0<=index<len(stations)-1:
            raise ValueError('Choose a shared cage control cell.')
        if chart.spans[axis]>=MAX_SPANS:
            raise ValueError('Cell refinement needs space for another span in both directions.')
        low,high=stations[index:index+2]
        def available(value):
            return (type(value) in (float,int) and math.isfinite(value) and
                    low+MIN_KNOT_GAP<value<high-MIN_KNOT_GAP and
                    min(abs(value-knot) for knot in knots)>MIN_KNOT_GAP)
        if chosen is None:
            chosen=next((low+(high-low)*f for f in (.5,.47,.53,.37,.63,.24,.76)
                         if available(low+(high-low)*f)),None)
        if not available(chosen):
            raise ValueError('Choose new shared knots inside the selected cell and away from existing knots.')
        parameters.append((float(chosen),low,high,axis,sign))
    result=args
    for value,_,_,axis,sign in parameters:
        result=insert_shared_volume_knot(result,axis,value if sign>0 else 1.-value)
    refined=shared_box_chart(result)
    anchors=[]
    for knots,(chosen,low,high,_,_) in zip(_face_knots(refined,side),parameters,strict=True):
        stations=_greville(knots)
        candidates=[i for i,value in enumerate(stations) if low<value<high]
        if not candidates:
            raise ValueError('No new shared pole fits inside the selected cell.')
        anchors.append(min(candidates,key=lambda i:(abs(stations[i]-chosen),i)))
    return result,(anchors[1],anchors[0])


def extend_shared_box_face(args,side,distance):
    """Continue the whole selected boundary with a tangent tensor slab.

    The previous volume map is unchanged on its old parameter subdomain.
    At the selected end, append one linear cubic continuation of each
    boundary control-row derivative. The explicit multiplicity-three join
    permits exact concatenation; the physical first derivatives match.
    """
    if shared_crease_records(args) or any(k in args for k in SHARED_LOCAL_CREASE_KEYS):
        raise ValueError('Extending a cage with a shared crease is not supported.')
    chart=shared_box_chart(args)
    if type(side) is not int or not 0<=side<6:
        raise ValueError('Choose a shared Form Box face.')
    axis=side//2
    if (type(distance) not in (int,float) or not math.isfinite(distance)
            or not .01<=distance<=10000.-chart.size[axis]
            or chart.spans[axis]+3>MAX_SPANS):
        raise ValueError('Choose a positive extension within the shared cage span and size limits.')
    origin=np.asarray(chart.origin)
    size=np.asarray(chart.size)
    world=chart.points*size+origin
    rows=np.moveaxis(world,2-axis,0)
    old=chart.knots[axis]
    negative=side%2==0
    if negative:
        rows=rows[::-1]
        old=tuple(1.-t for t in reversed(old))
    ratio=float(distance/size[axis])
    denominator=old[-1]-old[-5]
    tangent=DEGREE*(rows[-1]-rows[-2])/denominator
    addition=np.stack([rows[-1]+tangent*(ratio*i/3.) for i in (1,2,3)])
    length=1.+ratio
    join=1./length
    knots=tuple(t/length for t in old[:-4])+(join,)*3+(1.,)*4
    rows=np.concatenate((rows,addition),axis=0)
    new_origin=origin.copy()
    new_size=size.copy()
    new_size[axis]+=distance
    if negative:
        new_origin[axis]-=distance
        knots=tuple(1.-t for t in reversed(knots))
        rows=rows[::-1]
    points=(np.moveaxis(rows,0,2-axis)-new_origin)/new_size
    all_knots=list(chart.knots)
    all_knots[axis]=knots
    result=deepcopy(args)
    result['origin']=new_origin.tolist()
    result['size']=new_size.tolist()
    result[SHARED_EXTENDED_CAGE]=True
    result=_with_net(result,all_knots,points)
    amended=shared_box_chart(result)
    if shared_box_volume(amended)<=shared_box_volume(chart):
        raise ValueError('The shared face continuation did not add positive volume.')
    return result

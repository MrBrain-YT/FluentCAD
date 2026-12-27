"""A compact cubic carrier localizes a sharp station without moving its surroundings."""
from collections import Counter
from dataclasses import replace
import math

from OCP.BRep import BRep_Tool
import numpy as np
from scipy.interpolate import BSpline

from UI.model.curve_spans import make_curve_edge
from UI.model.form_box import FACE_AXES,FACE_AXIS_SIGNS
from UI.model.form_plane import DEGREE,_greville
from UI.model.form_shared_box import (
    SHARED_CROSSED_LOCAL_CREASES,SHARED_EXTENDED_CAGE,SHARED_LOCAL_CREASE,SHARED_LOCAL_CREASE_KEYS,
    SHARED_PAIRED_LOCAL_CREASES,SHARED_WEIGHTED_CAGE,local_crease_supports_crossing,
    shared_box_chart,shared_box_volume,
    native_shared_box_face,
    shared_crease_records,shared_local_crease_records,
)
from UI.model.shared_box_topology import _with_net,shared_loop_crease_location


def _carrier_coefficients(chart_knots, carrier_knots, index):
    """Express the originally authored basis in an independently refined carrier."""
    coefficients=np.zeros(len(carrier_knots)-DEGREE-1)
    coefficients[index]=1.
    spline=BSpline(carrier_knots,coefficients,DEGREE,extrapolate=False)
    extras=Counter(chart_knots)-Counter(carrier_knots)
    for knot,multiplicity in sorted(extras.items()):
        spline=spline.insert_knot(knot,multiplicity)
    if (tuple(spline.t)!=tuple(chart_knots) or not np.all(np.isfinite(spline.c))
            or np.min(spline.c)<-1.e-12 or np.max(spline.c)>1.+1.e-12):
        raise ValueError('Could not retain the local crease carrier under exact refinement.')
    return spline.c


def _bounded_hinge(knots, record):
    hinge=record['hinge']
    a,c=hinge['axis'],record['carrier_axis']
    d=next(index for index in range(3) if index not in (a,c))
    shape=tuple(len(k)-DEGREE-1 for k in knots[::-1])

    def axial(values, axis):
        dimensions=[1,1,1]
        dimensions[2-axis]=len(values)
        return np.asarray(values).reshape(dimensions)

    length=hinge['strength']*np.maximum(0.,np.asarray(_greville(knots[a]))-hinge['at'])
    weight=_carrier_coefficients(knots[c],record['carrier_knots'],record['basis'])
    displacement=np.zeros((*shape,3))
    # Separate tensor factors have degrees 1, 3 and 1. The selected
    # station is cubic C0; the carrier is zero beyond its four spans.
    displacement[...,d]=axial(length,a)*axial(weight,c)*axial(np.asarray(_greville(knots[d]))-.5,d)
    return displacement


def _carrier_rows(axis, knots):
    return tuple((axis,index,(knots[index],knots[index+4]))
                 for index in range(len(knots)-4) if 0.<knots[index]<knots[index+4]<1.)


def _without_local_repeat_knots(vector,hinge):
    station=hinge['at']
    index=vector.index(station)
    repeats=DEGREE-hinge['original_multiplicity']
    return (*vector[:index],*vector[index+repeats:])


def local_carrier_knots(chart,first,axis,carrier):
    vector=chart.knots[carrier]
    if first is not None and first['hinge']['axis']!=axis:
        if first['hinge']['axis']!=carrier:
            raise ValueError('Choose overlapping independent local crease carriers.')
        vector=_without_local_repeat_knots(vector,first['hinge'])
    return vector


def crossed_local_carrier_candidates(chart,first,axis,at):
    if axis==first['hinge']['axis']:
        return ()
    other=first['hinge']
    second={'axis':axis,'at':at,'original_multiplicity':chart.knots[axis].count(at)}
    if not local_crease_supports_crossing(first,second):
        return ()
    neutral=local_carrier_knots(chart,first,axis,other['axis'])
    return tuple(row for row in _carrier_rows(other['axis'],neutral)
                 if local_crease_supports_crossing(
                     {'carrier_axis':row[0],'basis':row[1],'carrier_knots':neutral},other))


def shared_local_carrier_candidates(chart, crease_axis):
    """Enumerate only bases whose two support limits are strictly interior."""
    if type(crease_axis) is not int or not 0<=crease_axis<3:
        raise ValueError('Choose a shared cage crease axis.')
    return tuple(candidate for axis,knots in enumerate(chart.knots) if axis!=crease_axis
                 for candidate in _carrier_rows(axis,knots))


def _save_local_records(args,records):
    params={key:value for key,value in args.items() if key not in SHARED_LOCAL_CREASE_KEYS}
    if len(records)==1:
        params[SHARED_LOCAL_CREASE]=records[0]
    elif len(records)==2:
        parallel=records[0]['hinge']['axis']==records[1]['hinge']['axis']
        marker=SHARED_PAIRED_LOCAL_CREASES if parallel else SHARED_CROSSED_LOCAL_CREASES
        params[marker]=sorted(records,key=lambda record:(record['hinge']['axis'],record['hinge']['at']))
    return params


def crease_shared_local_loop(args,side,row,col,mode,carrier_axis,basis,strength):
    records=shared_local_crease_records(args)
    if (len(records)>=2 or shared_crease_records(args)
            or any(key in args for key in (SHARED_EXTENDED_CAGE,SHARED_WEIGHTED_CAGE))):
        raise ValueError('A bounded local crease needs its own unextended shared cage.')
    if type(strength) not in (float,int) or not math.isfinite(strength) or not .001<=abs(strength)<=.35:
        raise ValueError('Enter a nonzero signed crease strength up to 35%.')
    chart=shared_box_chart(args)
    axis,at=shared_loop_crease_location(chart,side,row,col,mode)
    crossing=records and records[0]['hinge']['axis']!=axis
    candidates=(crossed_local_carrier_candidates(chart,records[0],axis,at) if crossing else
                shared_local_carrier_candidates(chart,axis))
    if type(carrier_axis) is not int or type(basis) is not int or not any(
            (carrier_axis,basis)==(a,i) for a,i,_ in candidates):
        raise ValueError('Choose overlapping independent local crease carriers.' if crossing else
                         'Choose a cubic carrier with two interior support boundaries.')
    carrier_knots=local_carrier_knots(chart,records[0] if records else None,axis,carrier_axis)
    multiplicity=chart.knots[axis].count(at)
    dimension=2-axis
    rows=np.moveaxis(chart.points,dimension,0)
    refined=BSpline(chart.knots[axis],rows,DEGREE,extrapolate=False).insert_knot(at,DEGREE-multiplicity)
    knots=list(chart.knots)
    knots[axis]=tuple(map(float,refined.t))
    record={'hinge':{'axis':axis,'at':at,'strength':float(strength),'original_multiplicity':multiplicity},
            'carrier_axis':carrier_axis,'carrier_knots':list(carrier_knots),'basis':basis}
    geometry=np.moveaxis(refined.c,0,dimension)+_bounded_hinge(knots,record)
    return _with_net(_save_local_records(args,(*records,record)),knots,geometry)


def _selected_local_record(args, axis, at):
    records=shared_local_crease_records(args)
    if not records:
        raise ValueError('This shared Form Box has no bounded local crease.')
    if axis is None and at is None and len(records)==1:
        return records, records[0]
    matches=[record for record in records if record['hinge']['axis']==axis and record['hinge']['at']==at]
    if len(matches)!=1:
        raise ValueError('Select one recorded local crease strip.')
    return records, matches[0]


def retune_shared_local_crease(args, strength, *, axis=None, at=None):
    """Replace only one compact hinge field, keeping the authored cage and all knots."""
    if type(strength) not in (float,int) or not math.isfinite(strength) or not .001<=abs(strength)<=.35:
        raise ValueError('Enter a nonzero signed crease strength up to 35%.')
    records,old=_selected_local_record(args,axis,at)
    chart=shared_box_chart(args)
    if strength==old['hinge']['strength']:
        return args
    new={**old,'hinge':{**old['hinge'],'strength':float(strength)}}
    amended=_save_local_records(args,tuple(new if record is old else record for record in records))
    delta={**old,'hinge':{**old['hinge'],'strength':float(strength)-old['hinge']['strength']}}
    points=chart.points+_bounded_hinge(chart.knots,delta)
    result=_with_net(amended,chart.knots,points)
    witnessed=shared_box_chart(result)
    expected=witnessed.points-_bounded_hinge(witnessed.knots,new)
    original=chart.points-_bounded_hinge(chart.knots,old)
    if np.max(np.abs(expected-original)*np.asarray(chart.size))>1.e-8:
        raise ValueError('Could not preserve the cage outside the chosen change of crease strength.')
    return result


def uncrease_shared_local_loop(args, *, axis=None, at=None):
    """Remove one localized displacement; preserve any exact later knot insertions."""
    records,record=_selected_local_record(args,axis,at)
    chart=shared_box_chart(args)
    hinge=record['hinge']
    axis,at=hinge['axis'],hinge['at']
    vector=chart.knots[axis]
    repeats=DEGREE-hinge['original_multiplicity']
    reduced=_without_local_repeat_knots(vector,hinge)
    count=len(reduced)-DEGREE-1
    matrix=BSpline(reduced,np.eye(count),DEGREE,extrapolate=False).insert_knot(at,repeats).c
    message='Removing the local crease would discard later cage edits.'
    if not np.all(np.isfinite(matrix)) or np.linalg.cond(matrix)>1.e5:
        raise ValueError(message)
    retained=chart.points-_bounded_hinge(chart.knots,record)
    dimension=2-axis
    rows=np.moveaxis(retained,dimension,0)
    candidate,_,rank,_=np.linalg.lstsq(matrix,rows.reshape(len(rows),-1),rcond=1.e-12)
    replay=(matrix@candidate).reshape(rows.shape)
    if (rank!=count or not np.all(np.isfinite(candidate))
            or np.max(np.abs(replay-rows)*np.asarray(chart.size))>1.e-8):
        raise ValueError(message)
    knots=list(chart.knots)
    knots[axis]=reduced
    restored=np.moveaxis(candidate.reshape((count,*rows.shape[1:])),0,dimension)
    result=_with_net(_save_local_records(args,tuple(other for other in records if other!=record)),knots,restored)
    if not math.isclose(shared_box_volume(replace(chart,points=retained)),
                        shared_box_volume(shared_box_chart(result)),rel_tol=1.e-10,abs_tol=1.e-8):
        raise ValueError(message)
    return result


def native_shared_local_crease_edges(chart,record):
    """Return only two clipped isoparametric traces on the actual native faces."""
    axis,at=record['hinge']['axis'],record['hinge']['at']
    carrier=record['carrier_axis']
    low,high=(record['carrier_knots'][record['basis']+step] for step in (0,4))
    edges=[]
    for side,axes in enumerate(FACE_AXES):
        if axis not in axes or carrier not in axes:
            continue
        hinge_dim=axes.index(axis)
        carrier_dim=axes.index(carrier)
        iso=at if FACE_AXIS_SIGNS[side][hinge_dim]==1 else 1.-at
        first,last=(low,high) if FACE_AXIS_SIGNS[side][carrier_dim]==1 else (1.-high,1.-low)
        surface=BRep_Tool.Surface_s(native_shared_box_face(chart,side).wrapped)
        curve=surface.UIso(iso) if hinge_dim==0 else surface.VIso(iso)
        edge=make_curve_edge(curve,first,last)
        if not edge.is_valid or edge.is_closed or edge.length<=1.e-8:
            raise ValueError('Could not verify the two clipped native local crease traces.')
        edges.append(edge)
    if len(edges)!=2:
        raise ValueError('Could not verify the two clipped native local crease traces.')
    return tuple(edges)

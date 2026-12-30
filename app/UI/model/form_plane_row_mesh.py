"""Independent row-local cubic spline cage, exact conversion to a tensor chart.

Each original V basis function owns an independently refined U basis, or
by exact transpose each original U basis owns an independent V basis. The
saved edit cage is ragged; it is not the common, dense native control net.
Positive row bases and the unchanged V basis give partition of unity. This
is a bounded non-tensor row-local spline, not an arbitrary T-spline solver.
"""
from bisect import bisect_right
from copy import deepcopy
from dataclasses import dataclass
import math


FORM_PLANE_ROW_MESH = 'local_mesh_rows'
FORM_PLANE_ROW_MESH_ARCHIVE = 897
FORM_PLANE_ROW_MESH_AXIS = 'local_mesh_axis'
FORM_PLANE_COLUMN_MESH_ARCHIVE = 898


@dataclass(frozen=True,slots=True)
class RowMeshRefinement:
    row: int
    inserted: tuple
    support: tuple
    offsets: tuple


@dataclass(frozen=True,slots=True)
class RowMesh:
    rows: tuple[RowMeshRefinement,...]
    row_knots: tuple
    axis: str = 'u'


def _lifting(knots, poles, inserted):
    from UI.model.form_plane import _insert_row

    for station in inserted:
        poles = _insert_row(knots,poles,station)
        position = bisect_right(knots,station)
        knots = (*knots[:position],station,*knots[position:])
    return knots,poles


def refine_row_mesh(spec,base,u,v,size,*,axis='u'):
    """Lift each original row from its own knots to the exact common basis."""
    from UI.model.form_plane import DEGREE,MAX_SPANS,MIN_KNOT_GAP

    if not isinstance(spec,list) or not 1<=len(spec)<=len(base):
        raise ValueError('Select one or more original local Form rows.')
    row_specs={}
    for record in spec:
        if (not isinstance(record,dict) or set(record)!={'row','knots','offsets_xyz'}
                or type(row:=record['row']) is not int or not 0<=row<len(base) or row in row_specs
                or not isinstance(raw:=record['knots'],list) or not 1<=len(raw)<=MAX_SPANS
                or any(type(k) not in (int,float) or not math.isfinite(k) or not MIN_KNOT_GAP<k<1.-MIN_KNOT_GAP for k in raw)):
            raise ValueError('Every original local Form row needs its own ordered internal knots.')
        knots=tuple(map(float,raw))
        if (any(b-a<=MIN_KNOT_GAP for a,b in zip(knots,knots[1:]))
                or any(min(abs(k-existing) for existing in u)<=MIN_KNOT_GAP for k in knots)):
            raise ValueError('Separate every local Form row knot from the original knots.')
        support=(v[row],v[row+DEGREE+1])
        if support==(0.,1.):
            raise ValueError('Choose an original control sequence with truly local transverse support.')
        offsets=record['offsets_xyz']
        if (not isinstance(offsets,list) or len(offsets)!=len(base[row])+len(knots)
                or any(not isinstance(p,list) or len(p)!=3 or any(type(value) not in (int,float)
                       or not math.isfinite(value) or abs(value)>(10.*min(size) if i==2 else 100000.)
                       for i,value in enumerate(p)) for p in offsets)):
            raise ValueError('Enter exactly one finite displacement per original refined row control point.')
        row_specs[row]=RowMeshRefinement(row,knots,support,tuple(tuple(p) for p in offsets))
    if list(row_specs)!=sorted(row_specs):
        raise ValueError('Keep the original local Form rows in cage order.')
    union=tuple(sorted({k for row in row_specs.values() for k in row.inserted}))
    if (len(u)-(2*DEGREE+1)+len(union)>MAX_SPANS
            or any(b-a<=MIN_KNOT_GAP for a,b in zip(union,union[1:]))):
        raise ValueError('Separate the combined local knots and keep at most eight native spans in the selected direction.')
    common, _ = _lifting(u,base[0],union)
    controls,native,row_knots=[],[],[]
    for j,poles in enumerate(base):
        row=row_specs.get(j)
        local_u,local_poles=_lifting(u,poles,row.inserted if row else ())
        if row:
            local_poles=tuple(tuple(a+b for a,b in zip(p,d,strict=True))
                              for p,d in zip(local_poles,row.offsets,strict=True))
        controls.append(local_poles);row_knots.append(local_u)
        target,lifted=_lifting(local_u,local_poles,tuple(k for k in union if k not in local_u))
        if target!=common:
            raise ValueError('The local Form rows did not lift to one exact native knot basis.')
        native.append(lifted)
    return common,tuple(controls),tuple(native),RowMesh(tuple(row_specs.values()),tuple(row_knots),axis)


def insert_row_mesh_knot(args,row,at,*,axis=None):
    """Exact local no-op insertion, including refinement of an already edited row."""
    from UI.model.form_plane import (_LOCAL_REFINEMENTS,CREASE_FIELDS,FORM_EXTENSION_FIELDS,POINT_PAIR,POINT_PAIR_AXIS,
                                    FORM_PLANE_WEIGHTED_METRIC,form_chart)

    if ({*(_LOCAL_REFINEMENTS-{FORM_PLANE_ROW_MESH,FORM_PLANE_ROW_MESH_AXIS,'local_row'}),*CREASE_FIELDS,*FORM_EXTENSION_FIELDS,
            'interior_point',POINT_PAIR,POINT_PAIR_AXIS,'global_knots',FORM_PLANE_WEIGHTED_METRIC}&args.keys()):
        raise ValueError('Independent row insertion needs an uncreased local Form row cage.')
    before=form_chart(args)
    existing=args.get(FORM_PLANE_ROW_MESH_AXIS,'u')
    frozen=FORM_PLANE_ROW_MESH in args or 'local_row' in args
    axis=existing if axis is None else axis
    if axis not in ('u','v') or frozen and axis!=existing:
        raise ValueError('Keep the original independent local Form direction.')
    size=args['spans'][0 if axis=='u' else 1]
    count=args['spans'][1 if axis=='u' else 0]+3
    if type(row) is not int or not 0<=row<count:
        raise ValueError('Select an original local Form control sequence.')
    result=deepcopy(args)
    if axis=='v':result[FORM_PLANE_ROW_MESH_AXIS]='v'
    if legacy:=result.pop('local_row',None):
        # Migration means exactly the same edited row and offsets, not a
        # reconstruction from sampled points or a globally baked cage.
        offsets_uv=legacy.get('offsets_uv',[[0.,0.] for _ in legacy['offsets']])
        result[FORM_PLANE_ROW_MESH]=[{'row':legacy['row'],'knots':[legacy['at']],
            'offsets_xyz':[[*uv,z] for uv,z in zip(offsets_uv,legacy['offsets'],strict=True)]}]
    records=result.setdefault(FORM_PLANE_ROW_MESH,[])
    original=next((record for record in records if record['row']==row),None)
    if original:
        from UI.model.form_plane import DEGREE,MIN_KNOT_GAP,_knots

        knots,_=_lifting(_knots(size),tuple((0.,) for _ in range(size+DEGREE)),original['knots'])
        if (type(at) not in (int,float) or not math.isfinite(at) or min(abs(at-k) for k in knots)<=MIN_KNOT_GAP
                or not MIN_KNOT_GAP<at<1.-MIN_KNOT_GAP):
            raise ValueError('Choose a separated new knot on this original local Form row.')
        _,offsets=_lifting(knots,tuple(tuple(p) for p in original['offsets_xyz']),(float(at),))
        original['knots']=sorted([*original['knots'],float(at)])
        original['offsets_xyz']=[list(p) for p in offsets]
    else:
        records.append({'row':row,'knots':[at],'offsets_xyz':[[0.,0.,0.] for _ in range(size+4)]})
        records.sort(key=lambda item:item['row'])
    form_chart(result)
    return result

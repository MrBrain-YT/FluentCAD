"""Finite bicubic T-spline charts from an authored rectilinear T-mesh.

In contrast to row-local/LR basis recipes, anchors are genuine vertices of
the original indexed edge skeleton. Their five local knots in each direction
are inferred by crossing actual perpendicular mesh lines. The exact
T-spline-to-tensor basis transform is assembled by Boehm knot insertion.
No sample fit, dense authored cage or artificial T-junction is involved.

Mathematical references (independent implementation):
Scott et al., ICES 2011/1106, section 2.2 (local knot vectors);
Li et al., ICES 2010/1040, sections 3–4 (basis transform and independence).
"""
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
import math

import numpy as np

from UI.model.form_t_topology import extraction_matrix, lift_coefficients, transfer_offsets, verify_surface

FORM_PLANE_T_MESH='t_spline_mesh'
FORM_PLANE_T_MESH_ARCHIVE=909
T_MESH_HOLES = 't_mesh_holes'
T_MESH_HOLES_ARCHIVE = 915
_LEGACY_MAX_SEGMENTS=12
# Keep the eight-span base cage independent of local refinement. At most
# 35 x 35 derived poles bound the dense coefficient matrix to 12 MiB.
MAX_T_SPANS = 32
MAX_T_SEGMENTS = 2 * (MAX_T_SPANS - 1) * ((MAX_T_SPANS + 1) // 2)
_REJECT='Choose an independent rectangular bicubic T-mesh.'
_LEGACY_REJECT='Choose an independent rectangular bicubic T-mesh with nonintersecting perpendicular T-junction extensions.'
_REGULAR_FIELDS={'origin','span','spans','heights','offsets_uv'}


@dataclass(frozen=True,slots=True)
class TMeshAnchor:
    index:tuple[int,int]
    u_knots:tuple
    v_knots:tuple
    weight:float
    point:tuple
    base_point:tuple

    @property
    def support(self):
        return (self.u_knots[0],self.u_knots[-1],self.v_knots[0],self.v_knots[-1])


@dataclass(frozen=True,slots=True)
class TMeshChart:
    anchors:tuple[TMeshAnchor,...]
    edges:tuple
    junctions:tuple
    extensions:tuple
    cells:tuple
    rank_margin:float
    partition_error:float

    @property
    def authored_count(self):return len(self.anchors)


@dataclass(frozen=True,slots=True)
class _Topology:
    u:tuple
    v:tuple
    anchors:tuple
    edges:tuple
    junctions:tuple
    extensions:tuple
    cells:tuple


def _native_union(original,values):
    from UI.model.form_plane import MIN_KNOT_GAP
    interior=tuple(sorted(set(original[4:-4])|set(values)))
    if (len(interior)+1>MAX_T_SPANS
            or any(b-a<MIN_KNOT_GAP for a,b in zip((0.,*interior),(*interior,1.)))):
        raise ValueError('Separate T-mesh knots by at least 0.0001 and use at most 32 spans per direction.')
    return (0.,)*4+interior+(1.,)*4


def _segments(raw, base_u, base_v, *, canonical=True):
    # Each new interior line can cover at most every other elementary
    # interval as a separate segment. Bound input work before sorting.
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_T_SEGMENTS:
        raise ValueError(_REJECT)
    parsed = []
    for segment in raw:
        if (not isinstance(segment, dict) or set(segment) != {'axis', 'at', 'from', 'to'}
                or type(segment['axis']) is not str or segment['axis'] not in ('u', 'v')
                or any(type(segment[k]) not in (int, float) or not 0. <= segment[k] <= 1.
                       for k in ('at', 'from', 'to'))):
            raise ValueError(_REJECT)
        axis = segment['axis']
        at, lo, hi = (float(segment[k]) for k in ('at', 'from', 'to'))
        base = base_v if axis == 'u' else base_u
        if at in base or not 0. < at < 1. or not lo < hi:
            raise ValueError(_REJECT)
        parsed.append((axis, at, lo, hi))
    ordered = sorted(parsed)
    if canonical and parsed != ordered:
        raise ValueError('Keep the original T-mesh segments in canonical order.')
    for previous, current in zip(ordered, ordered[1:]):
        if previous[:2] == current[:2] and previous[3] >= current[2]:
            raise ValueError('Separate or merge touching segments on the same T-mesh knot line.')
    return tuple(ordered)


def _cells(u,v,horizontal,vertical):
    """Check all positive-area elementary cells form disjoint rectangles.

    A missing edge merges its neighbors. A connected component must contain
    every cell in its rectangular extent, with no dangling internal edge.
    """
    imin,imax=3,len(u)-4;jmin,jmax=3,len(v)-4
    pending={(i,j) for i in range(imin,imax) for j in range(jmin,jmax)}
    result=[]
    while pending:
        stack=[min(pending)];region=set()
        while stack:
            i,j=stack.pop()
            if (i,j) not in pending:continue
            pending.remove((i,j));region.add((i,j))
            if i>imin and (i,j) not in vertical:stack.append((i-1,j))
            if i+1<imax and (i+1,j) not in vertical:stack.append((i+1,j))
            if j>jmin and (j,i) not in horizontal:stack.append((i,j-1))
            if j+1<jmax and (j+1,i) not in horizontal:stack.append((i,j+1))
        x0=min(i for i,j in region);x1=max(i for i,j in region)+1
        y0=min(j for i,j in region);y1=max(j for i,j in region)+1
        if (len(region)!=(x1-x0)*(y1-y0)
                or any((i,j) in vertical for i in range(x0+1,x1) for j in range(y0,y1))
                or any((j,i) in horizontal for i in range(x0,x1) for j in range(y0+1,y1))):
            raise ValueError('The T-mesh must tile its entire chart with rectangular faces and no dangling internal edges.')
        result.append((x0,x1,y0,y1))
    return tuple(sorted(result))


def _build_topology(raw,base_u,base_v):
    segments=_segments(raw,base_u,base_v)
    u=_native_union(base_u,[at for axis,at,_,_ in segments if axis=='v'])
    v=_native_union(base_v,[at for axis,at,_,_ in segments if axis=='u'])
    horizontal={(j,i) for j,k in enumerate(v) if k in base_v for i in range(len(u)-1)}
    vertical={(i,j) for i,k in enumerate(u) if k in base_u for j in range(len(v)-1)}
    for axis,at,lo,hi in segments:
        across,along=(v,u) if axis=='u' else (u,v)
        if lo not in along or hi not in along:
            raise ValueError('Terminate each T-mesh segment on original intersecting knot lines.')
        idx=across.index(at);left=along.index(lo);right=len(along)-1 if hi==1. else along.index(hi)
        edges=horizontal if axis=='u' else vertical
        edges.update((idx,k) for k in range(left,right))
    cells=_cells(u,v,horizontal,vertical)

    def rays(i,j):
        return ((j,i-1) in horizontal,(j,i) in horizontal,
                (i,j-1) in vertical,(i,j) in vertical)

    def h_cross(i,j):return (j,i-1) in horizontal or (j,i) in horizontal
    def v_cross(i,j):return (i,j-1) in vertical or (i,j) in vertical
    anchors=[];junctions=[];extensions=[]
    for j in range(1,len(v)-1):
        for i in range(1,len(u)-1):
            flags=rays(i,j);degree=sum(flags);h=any(flags[:2]);vv=any(flags[2:])
            if degree==1 or degree==2 and h and vv:
                raise ValueError('A T-mesh line cannot terminate without its perpendicular edge.')
            if 2<=i<len(u)-2 and 2<=j<len(v)-2 and h and vv:
                if degree not in (3,4):raise ValueError(_REJECT)
                ui=[k for k in range(len(u)) if v_cross(k,j)]
                vi=[k for k in range(len(v)) if h_cross(i,k)]
                a,b=ui.index(i),vi.index(j)
                if a<2 or a+2>=len(ui) or b<2 or b+2>=len(vi):raise ValueError(_REJECT)
                ku=tuple(u[k] for k in ui[a-2:a+3]);kv=tuple(v[k] for k in vi[b-2:b+3])
                if ku[0]==ku[-1] or kv[0]==kv[-1]:raise ValueError(_REJECT)
                anchors.append(((i,j),ku,kv))
                if degree==3 and 0.<u[i]<1. and 0.<v[j]<1.:
                    missing=flags.index(False)
                    if missing<2:
                        far=ui[a-2] if missing==0 else ui[a+2]
                        near=ui[a+1] if missing==0 else ui[a-1]
                        extension=('u',j,min(far,near),max(far,near))
                    else:
                        far=vi[b-2] if missing==2 else vi[b+2]
                        near=vi[b+1] if missing==2 else vi[b-1]
                        extension=('v',i,min(far,near),max(far,near))
                    junctions.append((i,j));extensions.append(extension)
    if not junctions:raise ValueError('Use at least one actual T-junction instead of a new global tensor cage.')
    # Connect consecutive authored vertices along each actual mesh line;
    # pass through non-anchor indices only while every intervening edge exists.
    anchor_ids={key for key,_,_ in anchors};edges=[]
    for i,j in sorted(anchor_ids):
        for axis in (0,1):
            limit=len(u) if axis==0 else len(v)
            for k in range((i if axis==0 else j)+1,limit):
                present=(j,k-1) in horizontal if axis==0 else (i,k-1) in vertical
                if not present:break
                key=(k,j) if axis==0 else (i,k)
                if key in anchor_ids:
                    edges.append(((i,j),key));break
    return _Topology(u,v,tuple(anchors),tuple(edges),tuple(junctions),tuple(extensions),cells)


def _legacy_limits(segments, extensions):
    h_ext = [row for row in extensions if row[0] == 'u']
    v_ext = [row for row in extensions if row[0] == 'v']
    if len(segments) > _LEGACY_MAX_SEGMENTS or any(
            h0 <= i <= h1 and v0 <= j <= v1 for _, j, h0, h1 in h_ext for _, i, v0, v1 in v_ext):
        raise ValueError(_LEGACY_REJECT)


def _rank_margin(matrix):
    singular = np.linalg.svd(matrix, compute_uv=False)
    if (len(singular) != matrix.shape[1] or not np.isfinite(singular).all()
            or singular[0] <= 0. or singular[-1] <= 1.e-8 * singular[0]):
        raise ValueError(_REJECT)
    return float(singular[-1] / singular[0])


def t_mesh_transform(segments, base_u, base_v, *, certified=False):
    """Return the ray topology and a certified nonnegative extraction.

    The historical entry point also requires disjoint extensions. In the
    extended mode the coefficient checks certify the complete basis.
    """
    topology = _build_topology(segments, base_u, base_v)
    if certified is not True:
        _legacy_limits(segments, topology.extensions)
    anchors = ((key, ku, kv, 1.) for key, ku, kv in topology.anchors)
    matrix = extraction_matrix(anchors, topology.u, topology.v)
    if not np.isfinite(matrix).all() or matrix.min() < -1.e-14:
        raise ValueError(_REJECT)
    rank = _rank_margin(matrix)
    # If nonuniform positive scaling is needed, accept only an exact
    # coefficient-space certificate of unity. Never fit a sampled surface.
    weights = np.ones(len(topology.anchors))
    if np.max(abs(matrix.sum(axis=1) - 1.)) > 1.e-12:
        weights, *_ = np.linalg.lstsq(matrix, np.ones(matrix.shape[0]), rcond=None)
    weighted = matrix * weights
    error = float(np.max(abs(weighted.sum(axis=1) - 1.)))
    if not np.isfinite(weights).all() or weights.min() <= 1.e-8 or not math.isfinite(error) or error > 1.e-12:
        raise ValueError('This T-mesh lacks a certified positive partition of unity.')
    if np.any(weights != 1.):
        rank = min(rank, _rank_margin(weighted))
    return topology, weighted, tuple(map(float, weights)), rank, error


def _base_cage(segments, rows, u, v):
    topology,matrix,weights,rank,error=t_mesh_transform(segments,u,v,certified=True)
    native_u,native_v=topology.u,topology.v
    # Exact coefficient lifting of the regular source, then algebraically
    # recover its unique position in this basis. Reject any nonzero residual.
    target=lift_coefficients(rows,u,v,native_u,native_v)
    # Work in relative local coordinates to avoid losing small displacements
    # on a chart far from origin. Unity makes this translation exact.
    reference=target[0].copy()
    base,*_=np.linalg.lstsq(matrix,target-reference,rcond=None);base+=reference
    if not np.isfinite(base).all() or np.max(abs(matrix@base-target))>2.e-8:
        raise ValueError('The original Form surface is not exactly representable in this T-mesh.')
    matrix.flags.writeable = base.flags.writeable = False
    return topology, matrix, weights, rank, error, base


@lru_cache(maxsize=3)
def _large_cage(parsed, rows, u, v):
    # A pointer drag changes offsets only. Cache immutable numeric inputs
    # and keep the expensive extraction private, never on a saved feature.
    segments = [{'axis': a, 'at': t, 'from': lo, 'to': hi} for a, t, lo, hi in parsed]
    return _base_cage(segments, rows, u, v)


def refine_t_mesh(spec,rows,u,v,size):
    if not isinstance(spec,dict) or set(spec)!={'segments','offsets_xyz'}:
        raise ValueError(_REJECT)
    segments = spec['segments']
    if isinstance(segments, list) and len(segments) > _LEGACY_MAX_SEGMENTS:
        prepared = _large_cage(_segments(segments, u, v), rows, u, v)
    else:
        prepared = _base_cage(segments, rows, u, v)
    topology, matrix, weights, rank, error, base = prepared
    native_u, native_v = topology.u, topology.v
    offsets=spec['offsets_xyz']
    if not isinstance(offsets,list) or len(offsets)>len(topology.anchors):raise ValueError(_REJECT)
    positions={key:i for i,(key,_,_) in enumerate(topology.anchors)}
    seen=[];authored=base.copy()
    for entry in offsets:
        if (not isinstance(entry,dict) or set(entry)!={'anchor','delta'}
                or not isinstance(key:=entry['anchor'],list) or len(key)!=2 or any(type(k) is not int for k in key)
                or tuple(key) not in positions or not isinstance(delta:=entry['delta'],list) or len(delta)!=3
                or any(type(x) not in (int,float) or not abs(x)<=(10*min(size) if k==2 else 100000.)
                       for k,x in enumerate(delta))):
            raise ValueError('Enter finite XYZ offsets for original T-mesh anchor identities only.')
        key=tuple(key)
        if seen and key<=seen[-1]:raise ValueError('Keep distinct T-mesh anchor offsets in canonical order.')
        seen.append(key);authored[positions[key]]+=delta
    native=(matrix@authored).reshape((len(native_v)-4,len(native_u)-4,3))
    if not np.isfinite(native).all():raise ValueError(_REJECT)
    anchors=tuple(TMeshAnchor(key,ku,kv,w,tuple(map(float,point)),tuple(map(float,old)))
                  for (key,ku,kv),w,point,old in zip(topology.anchors,weights,authored,base,strict=True))
    proof=TMeshChart(anchors,topology.edges,topology.junctions,topology.extensions,topology.cells,rank,error)
    return native_u,native_v,tuple(tuple(tuple(map(float,p)) for p in row) for row in native),proof


def create_t_mesh(args, segments, *, certified=False):
    """Create from a canonical list, retaining the original B71 defaults."""
    from UI.model.form_plane import form_chart

    allowed = _REGULAR_FIELDS | {'global_knots'} if certified is True else _REGULAR_FIELDS
    if not isinstance(args, dict) or not args.keys() <= allowed:
        raise ValueError('Choose an original regular Form Plane before creating a T-mesh.')
    form_chart(args)
    result = deepcopy(args)
    result[FORM_PLANE_T_MESH] = {'segments': deepcopy(segments), 'offsets_xyz': []}
    chart = form_chart(result)
    if certified is not True:
        _legacy_limits(segments, chart.t_mesh.extensions)
    return result


def _write_regular_offsets(result, offsets):
    """Absorb representable displacements when the last segment is removed."""
    nu = result['spans'][0] + 3
    heights = list(result['heights'])
    uv = [list(pair) for pair in result.get('offsets_uv', [(0., 0.)] * len(heights))]
    for (i, j), (dx, dy, dz) in offsets.items():
        k = j * nu + i
        uv[k][0] += dx
        uv[k][1] += dy
        heights[k] += dz
    result['heights'] = heights
    if 'offsets_uv' in result or any(x or y for x, y in uv):
        result['offsets_uv'] = uv


def edit_t_mesh_segments(args, segments) -> dict:
    """Replace the complete segment list while preserving the XYZ surface.

    This is the opt-in editor for certified crossings and nonuniform base
    grids. An empty replacement removes an existing mesh when representable.
    No input object is mutated, including on a failed transfer.
    """
    from UI.model.form_plane import form_chart

    if (not isinstance(args, dict) or not args.keys() <= _REGULAR_FIELDS | {'global_knots', FORM_PLANE_T_MESH, T_MESH_HOLES}
            or not isinstance(segments, list)):
        raise ValueError(_REJECT)
    before = form_chart(args)
    result = deepcopy(args)
    previous = result.pop(FORM_PLANE_T_MESH, None)
    holes = result.pop(T_MESH_HOLES, None)
    if holes and not segments:
        raise ValueError('Remove the cutouts before removing the last T-mesh line.')
    base = form_chart(result) if previous else before
    if segments:
        parsed = _segments(segments, base.u_knots, base.v_knots, canonical=False)
        ordered = [{'axis': axis, 'at': at, 'from': lo, 'to': hi} for axis, at, lo, hi in parsed]
        if previous and ordered == previous['segments']:
            return deepcopy(args)
        result[FORM_PLANE_T_MESH] = {'segments': ordered, 'offsets_xyz': []}
        if holes:
            result[T_MESH_HOLES] = holes
    elif previous is None:
        raise ValueError(_REJECT)

    after = form_chart(result) if segments else base
    if previous and previous['offsets_xyz']:
        offsets = {tuple(entry['anchor']): entry['delta'] for entry in previous['offsets_xyz']}
        moved = transfer_offsets(before, offsets, after)
        if segments:
            result[FORM_PLANE_T_MESH]['offsets_xyz'] = [
                {'anchor': list(key), 'delta': delta} for key, delta in sorted(moved.items())]
        else:
            _write_regular_offsets(result, moved)
        after = form_chart(result)
    verify_surface(before, after)
    return result


def move_t_mesh_anchors(args,keys,delta):
    from UI.model.form_plane import form_chart
    chart=form_chart(args)
    if (chart.t_mesh is None or not isinstance(keys,(tuple,list)) or not keys
            or not isinstance(delta,(tuple,list)) or len(delta)!=3
            # Two legal offsets can differ by at most 2 * 100000 mm.
            or any(type(x) not in (int,float) or not -200000.<=x<=200000. for x in delta)
            or any(not isinstance(key,(tuple,list)) or len(key)!=2 or any(type(k) is not int for k in key)
                   for key in keys)):
        raise ValueError('Choose original T-mesh anchor identities and finite XYZ displacement.')
    keys=tuple(map(tuple,keys));available={anchor.index for anchor in chart.t_mesh.anchors}
    if len(set(keys))!=len(keys) or not set(keys)<=available:
        raise ValueError('Choose original T-mesh anchor identities and finite XYZ displacement.')
    result=deepcopy(args);spec=result[FORM_PLANE_T_MESH]
    offsets={tuple(entry['anchor']):entry['delta'] for entry in spec['offsets_xyz']}
    for key in keys:offsets[key]=[a+b for a,b in zip(offsets.get(key,[0.,0.,0.]),delta,strict=True)]
    spec['offsets_xyz']=[{'anchor':list(key),'delta':values} for key,values in sorted(offsets.items()) if any(values)]
    form_chart(result)
    return result

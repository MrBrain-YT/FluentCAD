"""One independent two-axis local cubic basis refinement.

Replace a single original tensor-product basis function by four positive
weighted child functions. Other authored basis functions remain unrefined.
The four child control positions initially coincide at their parent; they
are independently editable by their exact basis identities. The parent
position is a common stored reference, not a fifth independent control.
The actual native tensor surface is derived by exact knot insertion, never
by fitting. This is a bounded locally refined spline, not general T-splines.
"""
from bisect import bisect_right
from copy import deepcopy
from dataclasses import dataclass
import math

import numpy as np

FORM_PLANE_LOCAL_TENSOR_BASIS='local_tensor_basis'
FORM_PLANE_LOCAL_TENSOR_ARCHIVE=902
_REJECT='Choose an independent interior local Form basis with nondegenerate U and V support.'


@dataclass(frozen=True,slots=True)
class LocalBasisChild:
    index: tuple
    u_knots: tuple
    v_knots: tuple
    weight: float
    point: tuple


@dataclass(frozen=True,slots=True)
class LocalTensorBasis:
    parent: tuple
    parent_point: tuple
    support: tuple
    inserted: tuple
    children: tuple
    authored_count: int
    rank_margin: float
    partition_error: float


def _insertion_operator(knots,station,index):
    from UI.model.form_plane import DEGREE,MIN_KNOT_GAP,MAX_SPANS,_insert_row
    count=len(knots)-DEGREE-1
    support=(knots[index],knots[index+DEGREE+1])
    if (type(station) not in (int,float) or not math.isfinite(station)
            or not support[0]+MIN_KNOT_GAP<station<support[1]-MIN_KNOT_GAP
            or support==(0.,1.) or min(abs(station-knot) for knot in knots)<=MIN_KNOT_GAP
            or len(knots)-2*DEGREE-1>=MAX_SPANS):
        raise ValueError(_REJECT)
    identity=tuple(tuple(float(i==j) for j in range(count)) for i in range(count))
    lifted=np.asarray(_insert_row(knots,identity,station))
    position=bisect_right(knots,station)
    refined=(*knots[:position],float(station),*knots[position:])
    parent=lifted[:,index]
    children=tuple(i for i,weight in enumerate(parent) if weight>0.)
    if (lifted.shape!=(count+1,count) or len(children)!=2 or children[1]!=children[0]+1
            or not np.isfinite(lifted).all() or lifted.min()<0.
            or np.max(np.abs(lifted.sum(axis=1)-1.))>1.e-12
            or any(parent[i]<=1.e-8 or refined[i]<support[0] or refined[i+4]>support[1]
                   for i in children)):
        raise ValueError(_REJECT)
    return refined,lifted,children,support


def refine_local_tensor_basis(spec,rows,u,v,size):
    from UI.model.form_plane import _insert_row
    if (not isinstance(spec,dict) or set(spec)!={'parent','u_at','v_at','offsets_xyz'}
            or not isinstance(parent:=spec['parent'],list) or len(parent)!=2
            or any(type(i) is not int for i in parent)):
        raise ValueError(_REJECT)
    row,column=parent;nv,nu=len(rows),len(rows[0])
    if not 0<row<nv-1 or not 0<column<nu-1:raise ValueError(_REJECT)
    offsets=spec['offsets_xyz']
    if (not isinstance(offsets,list) or len(offsets)!=4 or any(
            not isinstance(point,list) or len(point)!=3 or any(
                type(value) not in (int,float) or not math.isfinite(value)
                or abs(value)>(10.*min(size) if i==2 else 100000.)
                for i,value in enumerate(point)) for point in offsets)):
        raise ValueError('Enter exactly four finite local Form basis child displacements.')
    new_u,U,uc,us=_insertion_operator(u,spec['u_at'],column)
    new_v,V,vc,vs=_insertion_operator(v,spec['v_at'],row)
    # Columns express each independently authored basis in the same complete
    # native tensor basis. Keep all original functions except the parent.
    basis=[];authored=[]
    for j in range(nv):
        for i in range(nu):
            if (j,i)==(row,column):continue
            basis.append(np.outer(V[:,j],U[:,i]).ravel())
            authored.append(rows[j][i])
    parent_point=np.asarray(rows[row][column]);children=[]
    shape=(nv+1,nu+1);parent_column=np.outer(V[:,row],U[:,column])
    replacement=np.zeros(shape)
    for k,(j,i) in enumerate((j,i) for j in vc for i in uc):
        weight=float(V[j,row]*U[i,column])
        child=np.zeros(shape);child[j,i]=weight
        replacement+=child
        point=tuple(float(x) for x in parent_point+np.asarray(offsets[k]))
        children.append(LocalBasisChild((j,i),new_u[i:i+5],new_v[j:j+5],weight,point))
        basis.append(child.ravel());authored.append(point)
    matrix=np.column_stack(basis)
    partition_error=float(np.max(np.abs(matrix.sum(axis=1)-1.)))
    if (not np.isfinite(matrix).all() or matrix.min()<0. or partition_error>1.e-12
            or np.max(np.abs(replacement-parent_column))>1.e-12):
        raise ValueError('The local Form basis does not retain an exact positive partition of unity.')
    # An authored child must add an independent degree of freedom, not a
    # redundant coincident basis. A conservative numerical rank margin
    # is a refusal gate, not a claim of exact floating-point arithmetic.
    singular=np.linalg.svd(matrix,compute_uv=False)
    if len(singular)!=len(basis) or singular[-1]/singular[0]<=1.e-8:
        raise ValueError('The local Form basis children are not independently editable.')
    # With all four child controls at the parent, the exact surface must
    # be the original coarse chart. Check independent row/column lifting.
    no_op=np.asarray([*authored[:-4],*(tuple(parent_point) for _ in range(4))])
    first=tuple(_insert_row(u,points,spec['u_at']) for points in rows)
    lifted=tuple(zip(*(_insert_row(v,col,spec['v_at']) for col in zip(*first,strict=True)),strict=True))
    if np.max(np.abs((matrix@no_op).reshape((*shape,3))-np.asarray(lifted)))>1.e-8:
        raise ValueError('The local Form basis insertion did not preserve the original surface.')
    native=(matrix@np.asarray(authored)).reshape((*shape,3))
    if not np.isfinite(native).all():raise ValueError(_REJECT)
    witness=LocalTensorBasis((row,column),tuple(parent_point),(us,vs),(float(spec['u_at']),float(spec['v_at'])),
                             tuple(children),len(authored),float(singular[-1]/singular[0]),partition_error)
    return new_u,new_v,tuple(tuple(tuple(float(x) for x in p) for p in row) for row in native),witness


def insert_local_tensor_basis(args,row,column,u_at,v_at):
    """Exact no-op insertion on an original regular uniform Form Plane."""
    from UI.model.form_plane import form_chart
    if not args.keys() <= {'origin','span','spans','heights','offsets_uv'}:
        raise ValueError('The local two-axis Form basis needs an original regular unrefined cage.')
    result=deepcopy(args)
    result[FORM_PLANE_LOCAL_TENSOR_BASIS]={'parent':[row,column],'u_at':u_at,'v_at':v_at,
                                         'offsets_xyz':[[0.,0.,0.] for _ in range(4)]}
    form_chart(result)
    return result


def move_local_tensor_child(args,child,displacement):
    """Move exactly one authored child by an incremental XYZ displacement."""
    from UI.model.form_plane import form_chart
    chart=form_chart(args)
    if (chart.local_tensor_basis is None or type(child) is not int or not 0<=child<4
            or not isinstance(displacement,(list,tuple)) or len(displacement)!=3 or any(
                type(x) not in (int,float) or not math.isfinite(x) for x in displacement)):
        raise ValueError('Choose an original local Form basis child and finite XYZ displacement.')
    result=deepcopy(args);offsets=result[FORM_PLANE_LOCAL_TENSOR_BASIS]['offsets_xyz']
    offsets[child]=[a+b for a,b in zip(offsets[child],displacement,strict=True)]
    form_chart(result)
    return result


def move_local_tensor_original(args,row,column,displacement):
    """Move a surviving original control; the replaced parent is not editable."""
    from UI.model.form_plane import form_chart
    chart=form_chart(args)
    splits=chart.local_tensor_mesh.splits if chart.local_tensor_mesh is not None else (chart.local_tensor_basis,) if chart.local_tensor_basis is not None else ()
    if (not splits or type(row) is not int or type(column) is not int
            or not 0<=row<len(chart.control_rows) or not 0<=column<len(chart.control_rows[row])
            or (row,column) in {split.parent for split in splits}
            or not isinstance(displacement,(list,tuple)) or len(displacement)!=3 or any(
                type(x) not in (int,float) or not math.isfinite(x) for x in displacement)):
        raise ValueError('Choose a surviving original local Form control, not the replaced parent.')
    result=deepcopy(args);nu=result['spans'][0]+3;index=row*nu+column
    offsets=result.setdefault('offsets_uv',[[0.,0.] for _ in result['heights']])
    offsets[index]=[a+b for a,b in zip(offsets[index],displacement[:2],strict=True)]
    result['heights'][index]+=displacement[2]
    if not any(value for pair in offsets for value in pair):result.pop('offsets_uv')
    form_chart(result)
    return result


def eligible_local_tensor_parents(args):
    """Original interior basis indices that can receive non-global U/V insertions."""
    from UI.model.form_plane import form_chart,MAX_SPANS
    if not args.keys() <= {'origin','span','spans','heights','offsets_uv'}:return ()
    try:chart=form_chart(args)
    except ValueError:return ()
    if max(args['spans'])>=MAX_SPANS:return ()
    nu,nv=len(chart.control_rows[0]),len(chart.control_rows)
    return tuple((j,i) for j in range(1,nv-1) for i in range(1,nu-1)
                 if (chart.u_knots[i],chart.u_knots[i+4])!=(0.,1.)
                 and (chart.v_knots[j],chart.v_knots[j+4])!=(0.,1.))


def supports_local_tensor_basis(args):
    from UI.model.form_plane import form_chart
    try:
        from UI.model.form_plane_local_tensor_mesh import FORM_PLANE_LOCAL_TENSOR_MESH
        if FORM_PLANE_LOCAL_TENSOR_BASIS in args:return form_chart(args).local_tensor_basis is not None
        if FORM_PLANE_LOCAL_TENSOR_MESH in args:return form_chart(args).local_tensor_mesh is not None
        return bool(eligible_local_tensor_parents(args))
    except (ValueError,RuntimeError):return False

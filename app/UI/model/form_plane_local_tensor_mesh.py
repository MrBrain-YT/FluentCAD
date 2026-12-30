"""Multiple independent locally refined two-axis cubic basis parents.

Each original parent is replaced by its own four positive weighted child
basis functions. Distinct local knot vectors are retained, and exact
Boehm lifting derives one common native tensor net. Reject dependent child
functions instead of inventing or silently coalescing editable identities.
This is a bounded locally refined spline representation, not general T-splines.
"""
from copy import deepcopy
from dataclasses import dataclass
import math

import numpy as np

from UI.model.form_plane_local_tensor_basis import (
    FORM_PLANE_LOCAL_TENSOR_BASIS,LocalTensorBasis,refine_local_tensor_basis,
)

FORM_PLANE_LOCAL_TENSOR_MESH='local_tensor_mesh'
FORM_PLANE_LOCAL_TENSOR_MESH_ARCHIVE=903
MAX_LOCAL_TENSOR_PARENTS=4
_REJECT='Choose distinct original local Form basis parents with independently editable children.'


@dataclass(frozen=True,slots=True)
class LocalTensorMesh:
    splits: tuple[LocalTensorBasis,...]
    authored_count: int
    rank_margin: float
    partition_error: float



def _lift_delta(poles,old,new):
    # Local import avoids the form_plane / mosaic model import cycle.
    from UI.model.form_mosaic_joint_edit import _lift_delta as lift
    return lift(poles,old,new)


def _union_knots(original,refined):
    from UI.model.form_plane import MAX_SPANS,MIN_KNOT_GAP
    inner=tuple(sorted(set(original[4:-4]).union(*(set(knots[4:-4]) for knots in refined))))
    if (len(inner)+1>MAX_SPANS or any(b-a<=MIN_KNOT_GAP for a,b in zip((0.,*inner),(*inner,1.)))):
        raise ValueError('Separate the combined local Form basis knots and keep at most eight native spans in each direction.')
    return (0.,)*4+inner+(1.,)*4


def _operator(old,new):
    identity=tuple(tuple(float(i==j) for j in range(len(old)-4)) for i in range(len(old)-4))
    return np.asarray(_lift_delta(identity,old,new))


def _unit_lift(old,new,index):
    poles=tuple((float(i==index),) for i in range(len(old)-4))
    return np.asarray([p[0] for p in _lift_delta(poles,old,new)])


def refine_local_tensor_mesh(spec,rows,u,v,size):
    if not isinstance(spec,list) or not 2<=len(spec)<=MAX_LOCAL_TENSOR_PARENTS:
        raise ValueError(_REJECT)
    # First independently validate each original single-parent recipe. Its
    # local authored child identities and weights are independent of union knots.
    parts=tuple(refine_local_tensor_basis(record,rows,u,v,size) for record in spec)
    splits=tuple(part[3] for part in parts)
    replaced={split.parent for split in splits}
    if len(replaced)!=len(splits):raise ValueError(_REJECT)
    new_u=_union_knots(u,tuple(part[0] for part in parts));new_v=_union_knots(v,tuple(part[1] for part in parts))
    U,V=_operator(u,new_u),_operator(v,new_v)
    shape=(len(new_v)-4,len(new_u)-4)
    columns=[];authored=[];no_op=[]
    for j,row in enumerate(rows):
        for i,point in enumerate(row):
            if (j,i) in replaced:continue
            columns.append(np.outer(V[:,j],U[:,i]).ravel());authored.append(point);no_op.append(point)
    for (local_u,local_v,_,split) in parts:
        replacement=np.zeros(shape)
        for child in split.children:
            j,i=child.index
            coefficient=child.weight*np.outer(_unit_lift(local_v,new_v,j),_unit_lift(local_u,new_u,i))
            replacement+=coefficient;columns.append(coefficient.ravel())
            authored.append(child.point);no_op.append(split.parent_point)
        j,i=split.parent
        if np.max(np.abs(replacement-np.outer(V[:,j],U[:,i])))>1.e-12:
            raise ValueError('A local Form basis parent did not split into the exact original weighted basis.')
    matrix=np.column_stack(columns)
    partition_error=float(np.max(np.abs(matrix.sum(axis=1)-1.)))
    if not np.isfinite(matrix).all() or matrix.min()<0. or partition_error>1.e-12:
        raise ValueError('The local Form basis does not retain an exact positive partition of unity.')
    singular=np.linalg.svd(matrix,compute_uv=False)
    if len(singular)!=len(columns) or singular[-1]/singular[0]<=1.e-8:
        raise ValueError(_REJECT)
    # Independent exact row/column lifting of the whole original regular
    # cage; insertion of several unedited parent splits remains a no-op.
    first=tuple(_lift_delta(row,u,new_u) for row in rows)
    lifted=tuple(zip(*(_lift_delta(col,v,new_v) for col in zip(*first,strict=True)),strict=True))
    if np.max(np.abs((matrix@np.asarray(no_op)).reshape((*shape,3))-np.asarray(lifted)))>1.e-8:
        raise ValueError('The local Form basis insertion did not preserve the original surface.')
    native=(matrix@np.asarray(authored)).reshape((*shape,3))
    if not np.isfinite(native).all():raise ValueError(_REJECT)
    witness=LocalTensorMesh(splits,len(authored),float(singular[-1]/singular[0]),partition_error)
    return new_u,new_v,tuple(tuple(tuple(float(x) for x in p) for p in row) for row in native),witness


def insert_additional_local_tensor_parent(args,row,column,u_at,v_at):
    """Promote one existing split, retaining its exact authored offsets."""
    from UI.model.form_plane import form_chart
    chart=form_chart(args)
    if chart.local_tensor_basis is None and chart.local_tensor_mesh is None:
        raise ValueError('Choose an existing independent local Form basis before adding another parent.')
    result=deepcopy(args)
    if FORM_PLANE_LOCAL_TENSOR_BASIS in result:
        result[FORM_PLANE_LOCAL_TENSOR_MESH]=[result.pop(FORM_PLANE_LOCAL_TENSOR_BASIS)]
    records=result[FORM_PLANE_LOCAL_TENSOR_MESH]
    records.append({'parent':[row,column],'u_at':u_at,'v_at':v_at,'offsets_xyz':[[0.,0.,0.] for _ in range(4)]})
    form_chart(result)
    return result


def move_local_tensor_mesh_child(args,parent,child,displacement):
    """Original parent tuple + local child index, never a derived-grid index."""
    from UI.model.form_plane import form_chart
    chart=form_chart(args)
    if (chart.local_tensor_mesh is None or not isinstance(parent,(list,tuple)) or len(parent)!=2
            or any(type(i) is not int for i in parent)
            or type(child) is not int or not 0<=child<4
            or not isinstance(displacement,(list,tuple)) or len(displacement)!=3 or any(
                type(x) not in (int,float) or not math.isfinite(x) for x in displacement)):
        raise ValueError('Choose an original local Form basis child and finite XYZ displacement.')
    result=deepcopy(args)
    matches=[record for record in result[FORM_PLANE_LOCAL_TENSOR_MESH] if tuple(record['parent'])==tuple(parent)]
    if len(matches)!=1:raise ValueError(_REJECT)
    offsets=matches[0]['offsets_xyz']
    offsets[child]=[a+b for a,b in zip(offsets[child],displacement,strict=True)]
    form_chart(result)
    return result


def eligible_additional_local_tensor_parents(args):
    from UI.model.form_plane import form_chart
    from UI.model.form_plane_local_tensor_basis import eligible_local_tensor_parents
    try:chart=form_chart(args)
    except ValueError:return ()
    splits=chart.local_tensor_mesh.splits if chart.local_tensor_mesh is not None else (chart.local_tensor_basis,) if chart.local_tensor_basis is not None else ()
    if not splits or len(splits)>=MAX_LOCAL_TENSOR_PARENTS:return ()
    replaced={split.parent for split in splits}
    base={k:v for k,v in args.items() if k not in (FORM_PLANE_LOCAL_TENSOR_MESH,FORM_PLANE_LOCAL_TENSOR_BASIS)}
    return tuple(parent for parent in eligible_local_tensor_parents(base) if parent not in replaced)

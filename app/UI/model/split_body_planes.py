"""Transactional multi-plane partition with stable per-cell side identities."""

from dataclasses import dataclass
import math

import build123d as cad
from OCP.BOPAlgo import BOPAlgo_Splitter
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Standard import Standard_Failure

from UI.model.body_visibility import resolve_solid_body_reference
from UI.model.boundary_fill import _corners, _plane_tool, _signed_side
from UI.model.split_body import splitting_plane
from UI.model.surface_construction_axis import SURFACE_PLANE, resolve_planar_surface
from UI.model.transforms import body_index_for_face
from UI.model.operation_geometry import resolve_operation_geometry

MULTI_PLANE_SPLIT = 'split_planes'
SURFACE_SPLIT_PLANES_ARCHIVE = 628
MAX_SPLIT_PLANES = 6
MAX_SPLIT_CELLS = 32


@dataclass(frozen=True)
class PlanePartition:
    shape: cad.Part
    target_index: int
    signatures: tuple[str, ...]
    planes: tuple[cad.Plane, ...]

    def body_names(self, original, feature_id):
        i = self.target_index
        return (*original[:i], *(f'body:{feature_id}:cell:{key}' for key in self.signatures), *original[i+1:])


def surface_split_tool_ids(args):
    record = args.get(MULTI_PLANE_SPLIT)
    choices = record.get('tools') if isinstance(record, dict) else None
    if not isinstance(choices, list):
        return ()
    keys = []
    for row in choices:
        plane = row.get('plane') if isinstance(row, dict) else None
        if isinstance(plane, dict) and plane.get('kind') == SURFACE_PLANE:
            reference = plane.get('reference')
            if isinstance(reference, dict) and isinstance(identity := reference.get('feature_id'), str):
                keys.append(identity)
    return tuple(dict.fromkeys(keys))


def root_surface_plane_allowed(features, surface_id):
    from UI.model.component_sketch_scope import SKETCH_SCOPE
    from UI.model.feature_graph import feature_dependencies

    known = {item.id: item for item in features}
    pending, reviewed = [surface_id], set()
    while pending:
        key = pending.pop()
        if key in reviewed:
            continue
        step = known.get(key)
        if (step is None or step.suppressed or step.kind.startswith(('component_', 'joint_'))
                or SKETCH_SCOPE in step.parameters):
            return False
        reviewed.add(key)
        pending.extend(feature_dependencies(step) - reviewed)
    return True


def split_plane_dependencies(args):
    record = args.get(MULTI_PLANE_SPLIT)
    choices = record.get('tools') if isinstance(record, dict) else None
    if not isinstance(choices, list):
        return ()
    result = list(surface_split_tool_ids(args))
    for row in choices:
        tool = row.get('plane') if isinstance(row, dict) else None
        if isinstance(tool, dict) and tool.get('kind') == 'plane' and isinstance(tool.get('feature_id'), str):
            result.append(tool['feature_id'])
    return tuple(dict.fromkeys(result))


def _review_tools(rows):
    if not isinstance(rows, list) or not 2 <= len(rows) <= MAX_SPLIT_PLANES:
        raise ValueError(f'Choose 2–{MAX_SPLIT_PLANES} splitting planes.')
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'plane','offset'}:
            raise ValueError('Each reviewed splitting plane needs its own offset.')
        selection = row['plane']
        if (not isinstance(selection, dict) or selection.get('kind') not in ('plane','face',SURFACE_PLANE)
                or type(row['offset']) not in (int,float,str)):
            raise ValueError('Choose a datum plane, origin plane or reviewed planar face.')
        if selection.get('kind') == 'face' and (set(selection) != {'kind','reference'}
                or not isinstance(selection['reference'],dict) or selection['reference'].get('kind')!='face'):
            raise ValueError('Use one stable planar face on a second body, not an index into current geometry.')
        if selection.get('kind') == 'plane' and set(selection) not in (
                {'kind','feature_id'}, {'kind','origin','normal'}):
            raise ValueError('Choose an origin plane or an earlier saved plane.')
    return rows


def _coincident(first, second, tol):
    return (first.z_dir.cross(second.z_dir).length <= 1.e-9 and
            abs((first.origin-second.origin).dot(first.z_dir)) <= tol)


def _has_interface(cell, plane, tol):
    for face in cell.faces():
        if face.geom_type != cad.GeomType.PLANE or face.area <= tol**2:
            continue
        if abs(face.normal_at().dot(plane.z_dir)) < 1.-1.e-9:
            continue
        center = face.center()
        if abs((center-plane.origin).dot(plane.z_dir)) <= tol:
            return True
    return False


def partition_by_planes(stock, target, planes, *, minimum=2):
    """Split only the nominated solid; certify coverage and distinct sign keys."""
    bodies = tuple(stock.solids())
    planes = tuple(planes)
    if (type(target) is not int or not 0 <= target < len(bodies) or minimum not in (1, 2) or not minimum <= len(planes) <= MAX_SPLIT_PLANES
            or any(not isinstance(plane, cad.Plane) for plane in planes)):
        raise ValueError('Select one target solid and several valid splitting planes.')
    original = bodies[target]
    if not original.is_valid or not math.isfinite(original.volume) or original.volume <= 1.e-9:
        raise ValueError('The selected target is not a finite closed solid.')
    frame_size = original.bounding_box().size.length
    tol = max(1.e-7, 1.e-9*frame_size)
    if any(_coincident(first, second, tol) for i, first in enumerate(planes) for second in planes[:i]):
        raise ValueError('The same final plane is selected more than once, after offsets.')
    points = _corners(original.bounding_box())
    for i, plane in enumerate(planes, 1):
        distances = [(cad.Vector(point)-plane.origin).dot(plane.z_dir) for point in points]
        if min(distances) >= -tol or max(distances) <= tol:
            raise ValueError(f'Splitting plane {i} must pass through the interior of the target.')
    splitter = BOPAlgo_Splitter()
    splitter.SetNonDestructive(True)
    try:
        # A true copy protects old face selections/geometry if OCCT adjusts
        # shared tolerances near a crossing of several plane tools.
        clone = BRepBuilderAPI_Copy(original.wrapped, True, False)
        if not clone.IsDone():
            raise ValueError('Could not isolate the selected target for splitting.')
        splitter.AddArgument(clone.Shape())
        for plane in planes:
            splitter.AddTool(_plane_tool(plane,points).wrapped)
        splitter.Perform()
        if splitter.HasErrors() or splitter.Shape().IsNull():
            raise ValueError('The splitting planes did not produce valid solid cells.')
        cells = tuple(cad.Compound(splitter.Shape()).solids())
        if (not 2 <= len(cells) <= MAX_SPLIT_CELLS or any(not b.is_valid or not math.isfinite(b.volume)
                                                        or b.volume <= 1.e-9 for b in cells)):
            raise ValueError(f'The plane set must produce 2–{MAX_SPLIT_CELLS} valid cells.')
        if not math.isclose(sum(b.volume for b in cells),original.volume,rel_tol=5.e-8,abs_tol=1.e-7):
            raise ValueError('The plane set did not preserve the exact target volume.')
        signs = [tuple(_signed_side(cell, plane) for plane in planes) for cell in cells]
        for j, plane in enumerate(planes):
            participants = {sign[j] for cell, sign in zip(cells,signs,strict=True) if _has_interface(cell,plane,tol)}
            if participants != {-1,1}:
                raise ValueError(f'Splitting plane {j+1} did not create an interior boundary.')
        keys = tuple(''.join('p' if side > 0 else 'n' for side in sign) for sign in signs)
        if len(set(keys)) != len(keys):
            raise ValueError('Multiple disconnected pieces occupy the same plane sides. Use a smaller plane set.')
        ordered = dict(sorted(zip(keys,cells,strict=True)))
        result = cad.Part([*bodies[:target],*ordered.values(),*bodies[target+1:]])
        if not result.is_valid or len(result.solids())!=len(bodies)-1+len(ordered):
            raise ValueError('The operation failed to preserve the original solid list.')
        return PlanePartition(result,target,tuple(ordered),planes)
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('OpenCascade could not resolve the reviewed plane partition.') from exc


def prepare_plane_partition(stock, source_id, names, target, rows, results, number):
    planes=[]
    for row in _review_tools(rows):
        selection=row['plane']
        if selection.get('kind')=='face':
            face_index,_=resolve_operation_geometry(selection,stock,source_id,names)
            if body_index_for_face(stock,face_index)==target:
                raise ValueError('For a planar face tool, pick a different solid from the target.')
        offset = number(row['offset'])
        if selection.get('kind') == SURFACE_PLANE:
            if not math.isfinite(offset):
                raise ValueError('Enter a finite plane offset.')
            support = resolve_planar_surface(selection, results)
            planes.append(cad.Plane(support.origin + support.z_dir * offset, x_dir=support.x_dir, z_dir=support.z_dir))
        else:
            planes.append(splitting_plane(selection,offset,stock,source_id,names,results))
    return partition_by_planes(stock,target,planes)


def rebuild_plane_partition(stock, source_id, names, args, results, number):
    if (not isinstance(args,dict) or set(args)!={MULTI_PLANE_SPLIT,'target'} or
            not isinstance(record:=args[MULTI_PLANE_SPLIT],dict) or set(record)!={'tools','cells','normals'}):
        raise ValueError('Invalid reviewed multi-plane Split Body settings.')
    rows=_review_tools(record['tools'])
    expected=record['cells']
    if (not isinstance(expected,list) or not 2 <= len(expected)<=MAX_SPLIT_CELLS or
            any(not isinstance(key,str) or len(key)!=len(rows) or set(key)-{'n','p'} for key in expected) or
            expected!=sorted(set(expected))):
        raise ValueError('Invalid stable Split Body cell side keys.')
    normals = record['normals']
    if (not isinstance(normals, list) or len(normals) != len(rows)
            or any(not isinstance(n,list) or len(n)!=3 or
                   any(type(x) not in (int,float) or not math.isfinite(x) or abs(x)>1.00000001 for x in n)
                   or abs(math.hypot(*n)-1.)>1.e-8 for n in normals)):
        raise ValueError('Invalid reviewed splitting plane directions.')
    target=resolve_solid_body_reference(args['target'],stock.solids(),names)
    partition=prepare_plane_partition(stock,source_id,names,target,rows,results,number)
    if any(plane.z_dir.dot(cad.Vector(n)) <= 1.e-7 for plane,n in zip(partition.planes,normals,strict=True)):
        raise ValueError('A splitting plane reversed its reviewed side. Review the split again.')
    if partition.signatures != tuple(expected):
        raise ValueError('The split now produces different cells. Open the operation and review the new partition.')
    return partition

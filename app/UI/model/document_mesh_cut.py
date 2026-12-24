"""Clip indexed triangles by a world or datum plane, optionally closing the cut."""
from dataclasses import dataclass
import itertools
import math

import numpy as np

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_cap import close_planar_cut
from UI.model.mesh_diagnostics import _edge_groups, diagnose_mesh


INDEXED_FILL = 'indexed'
SPLIT_FACES = 'split_faces'
_PLANE_AXIS = {'YZ': 0, 'XZ': 1, 'XY': 2}
_STATES = tuple(itertools.product((-1, 0, 1), repeat=3))



@dataclass(frozen=True)
class DatumCutFrame:
    origin: tuple
    x_direction: tuple
    normal: tuple

    @classmethod
    def from_planar_face(cls, face):
        from build123d import GeomType, Plane

        if face.geom_type != GeomType.PLANE:
            return None
        frame = cls(tuple(face.center()), tuple(Plane(face).x_dir), tuple(face.normal_at()))
        frame.basis()  # Do not offer a nearly singular or invalid frame in the UI.
        return frame

    def basis(self):
        origin, x, z = (np.asarray(row, dtype=float) for row in (self.origin, self.x_direction, self.normal))
        if any(row.shape != (3,) or not np.isfinite(row).all() for row in (origin, x, z)):
            raise ValueError('Choose a valid construction plane for the cut.')
        x_scale, z_scale = np.linalg.norm(x), np.linalg.norm(z)
        if min(x_scale, z_scale) <= 1.e-12 or not np.isfinite(x_scale + z_scale):
            raise ValueError('Choose a valid construction plane for the cut.')
        x, z = x / x_scale, z / z_scale
        cosine = float(np.dot(x, z))
        if abs(cosine) > 1.e-8:
            raise ValueError('Choose a valid construction plane for the cut.')
        x = x - cosine * z
        x /= np.linalg.norm(x)
        return origin, np.column_stack((x, np.cross(z, x), z))


def _edge_id(left, right, stride):
    return np.minimum(left, right).astype(np.int64) * stride + np.maximum(left, right)


def _shared_cut_edges(faces, states, points, axis, offset):
    """One exact intersection per source edge, reused by both outputs."""
    stride = len(points)
    crosses = []
    for edge in range(3):
        end = (edge + 1) % 3
        hits = states[:, edge] * states[:, end] == -1
        crosses.append(_edge_id(faces[hits, edge], faces[hits, end], stride))
    edge_ids = np.unique(np.concatenate(crosses))
    starts = points[edge_ids // stride]
    ends = points[edge_ids % stride]
    along = (offset - starts[:, axis]) / (ends[:, axis] - starts[:, axis])
    cut_points = starts + (ends - starts) * along[:, None]
    cut_points[:, axis] = offset
    return edge_ids, np.concatenate((points, cut_points))


def _clip_side(faces, codes, edge_ids, points, original_count, sign, cancelled, *, labels=None):
    pieces = []
    piece_groups = []
    order = np.argsort(codes, kind='stable')
    limits = np.searchsorted(codes[order], np.arange(28))
    for code, states in enumerate(_STATES):
        if cancelled is not None and cancelled():
            return None
        selected = order[limits[code]:limits[code + 1]]
        subset = faces[selected]
        if not len(subset):
            continue
        polygon = []
        for vertex, state in enumerate(states):
            end = (vertex + 1) % 3
            if state * sign >= 0:
                polygon.append(subset[:, vertex])
            if state * states[end] == -1:
                encoded = _edge_id(subset[:, vertex], subset[:, end], original_count)
                polygon.append(original_count + np.searchsorted(edge_ids, encoded))
        # Clip against one plane, so triangles become at most quads.
        for index in range(1, len(polygon) - 1):
            pieces.append(np.column_stack((polygon[0], polygon[index], polygon[index + 1])))
            if labels is not None:
                piece_groups.append(labels[selected])
    if not pieces:
        raise ValueError('The plane did not create two nonempty mesh sides.')
    triangles = np.concatenate(pieces)
    vertices, remapped = np.unique(triangles.ravel(), return_inverse=True)
    geometry = TriangleGeometry(points[vertices].astype('<f8', copy=False).tobytes(),
                                remapped.astype('<u4', copy=False).tobytes())
    after = diagnose_mesh(geometry)
    if after.non_manifold_edges or after.inconsistent_edges or after.degenerate_faces or after.duplicate_faces:
        raise ValueError('The cut produced invalid geometry. No mesh was added.')
    return geometry, vertices, np.concatenate(piece_groups) if labels is not None else None


def cut_mesh_copy(geometry, plane, offset, mode='split', *, fill=False, cancelled=None):
    """Return one or both independent geometry sides for legacy callers."""
    if mode == SPLIT_FACES:
        raise ValueError('Choose a supported plane and cut mode.')
    result = _cut_mesh(geometry, plane, offset, mode, fill=fill, cancelled=cancelled)
    return None if result is None else tuple((sign, side) for sign, side, _ in result)


def cut_mesh_document_copy(source, plane, offset, mode='split', *, fill=False, cancelled=None):
    """Retain each split triangle's source group and label entirely new caps."""
    if mode == SPLIT_FACES:
        raise ValueError('Choose a supported plane and cut mode.')
    labels = source.group_labels if source.face_groups else None
    return _cut_mesh(source.geometry, plane, offset, mode, fill=fill, cancelled=cancelled, labels=labels)


def plane_for_authored_mesh(projection, plane, offset):
    """Express a world-space cut in the source storage frame without moving vertices."""
    attachment = projection.authored.attachment
    if attachment is None:
        return plane, offset
    pose, stored=projection.pose,attachment.authored_frame
    if pose.equivalent(stored):
        return plane, offset
    if isinstance(plane,DatumCutFrame):
        origin,basis=plane.basis()
    else:
        if not isinstance(plane,str) or plane not in _PLANE_AXIS:
            raise ValueError('Choose a supported plane and cut mode.')
        axis=_PLANE_AXIS[plane]
        x,z=np.eye(3)[(axis+1)%3],np.eye(3)[axis]
        origin,basis=np.zeros(3),np.column_stack((x,np.cross(z,x),z))
    rotation=stored.axes @ pose.axes.T
    point=pose.points_to(origin,stored)
    return DatumCutFrame(tuple(point),tuple(rotation @ basis[:,0]),tuple(rotation @ basis[:,2])),offset


def split_mesh_document_faces(source, plane, offset, *, cancelled=None):
    """Subdivide the crossing triangles in one mesh; no caps, split, or weld."""
    labels = source.group_labels if source.face_groups else None
    result = _cut_mesh(source.geometry,plane,offset,SPLIT_FACES,fill=False,cancelled=cancelled,labels=labels)
    return None if result is None else result[0][1:]


def _boundary_edges(faces, count):
    records,groups=_edge_groups(faces,count)
    codes=records[groups[0]]>>1
    return np.column_stack((codes//count,codes%count)).astype(np.int64)


def _expected_split_boundary(geometry, edge_ids):
    count=geometry.point_count
    boundary=_boundary_edges(geometry.faces,count)
    if not len(boundary):
        return boundary
    keys=_edge_id(boundary[:,0],boundary[:,1],count)
    positions=np.searchsorted(edge_ids,keys)
    in_range=positions<len(edge_ids)
    split=np.zeros(len(keys),dtype=bool)
    split[in_range]=edge_ids[positions[in_range]]==keys[in_range]
    new=count+positions[split]
    result=np.concatenate((boundary[~split],np.column_stack((boundary[split,0],new)),
                            np.column_stack((boundary[split,1],new))))
    return np.sort(result,axis=1)


def _rejoin_split_faces(geometry, points, edge_ids, clipped, original):
    # Side-local compact IDs refer back to one original indexed point pool.
    # Joint compaction remaps once and never welds nearby coordinates.
    triangles=np.concatenate([vertices[side.faces] for side,vertices,_ in clipped])
    vertices, remapped=np.unique(triangles.ravel(),return_inverse=True)
    combined=TriangleGeometry(points[vertices].astype('<f8',copy=False).tobytes(),
                             remapped.astype('<u4',copy=False).tobytes())
    after=diagnose_mesh(combined)
    fail='The split faces could not keep the original mesh topology. No mesh was changed.'
    if (after.non_manifold_edges or after.inconsistent_edges or after.degenerate_faces or after.duplicate_faces
            or after.coincident_vertices or not math.isclose(after.area_mm2,original.area_mm2,rel_tol=1.e-9,abs_tol=1.e-9)):
        raise ValueError(fail)
    proven=vertices[_boundary_edges(combined.faces,combined.point_count)]
    required=_expected_split_boundary(geometry,edge_ids)
    if (proven.shape!=required.shape or
            not np.array_equal(proven[np.lexsort(proven.T[::-1])],required[np.lexsort(required.T[::-1])])):
        raise ValueError(fail)
    groups=b''
    if clipped[0][2] is not None:
        inherited=np.concatenate([row[2] for row in clipped])
        groups=inherited.astype('<u4',copy=False).tobytes()
    return ((0,combined,groups),)


def _cut_mesh(geometry, plane, offset, mode, *, fill, cancelled, labels=None):
    if type(fill) is not bool and not (type(fill) is str and fill == INDEXED_FILL):
        raise ValueError('Choose a supported cut fill type.')
    datum = isinstance(plane, DatumCutFrame)
    if (not datum and (not isinstance(plane, str) or plane not in _PLANE_AXIS)
            or mode not in ('positive', 'negative', 'split', SPLIT_FACES)):
        raise ValueError('Choose a supported plane and cut mode.')
    if mode == SPLIT_FACES and fill:
        raise ValueError('Split Faces keeps one mesh and does not add caps.')
    original_points = geometry.points
    if datum:
        origin, basis = plane.basis()
        points = (original_points - origin) @ basis
        axis = 2
    else:
        axis = _PLANE_AXIS[plane]
        points = original_points
    offset = float(offset)
    faces = geometry.faces
    if not math.isfinite(offset):
        raise ValueError('Use a plane that crosses the mesh.')
    tolerance = max(1e-10, 64 * np.spacing(max(abs(offset), np.max(np.abs(points[:, axis])), 1.)))
    distance = points[:, axis] - offset
    if distance.min() >= -tolerance or distance.max() <= tolerance:
        raise ValueError('Use a plane that crosses the mesh.')
    on_plane = np.abs(distance) <= tolerance
    side = np.sign(distance).astype(np.int8)
    side[on_plane] = 0
    states = side[faces]
    codes = (1 + states[:, 0]) * 9 + (1 + states[:, 1]) * 3 + (1 + states[:, 2])
    if (codes == 13).any():
        raise ValueError('The plane is on a triangle face. Move it slightly and try again.')
    if cancelled is not None and cancelled():
        return None
    original = diagnose_mesh(geometry)
    if (original.non_manifold_edges or original.inconsistent_edges or original.duplicate_faces
            or original.degenerate_faces or original.coincident_vertices):
        raise ValueError('Repair the mesh before cutting it.')
    if fill and original.boundary_edges:
        raise ValueError('Fill needs a closed source mesh.')
    if cancelled is not None and cancelled():
        return None
    # Snap shared vertices, not one coordinate per triangle.
    snapped = points.copy()
    snapped[on_plane, axis] = offset
    edge_ids, output_points = _shared_cut_edges(faces, states, snapped, axis, offset)
    if datum:
        # Preserve every untouched source vertex exactly. Use one set of
        # world-space intersections for both sides to retain identical seams.
        unchanged = original_points.copy()
        unchanged[on_plane] -= distance[on_plane, None] * basis[:, 2]
        world_points = np.vstack((unchanged, origin + output_points[len(points):] @ basis.T))
    if mode == SPLIT_FACES:
        if not len(edge_ids):
            raise ValueError('Choose a plane that actually subdivides mesh faces.')
        paired=[]
        for sign in (1,-1):
            side_result=_clip_side(faces,codes,edge_ids,output_points,len(points),sign,cancelled,labels=labels)
            if side_result is None:
                return None
            paired.append(side_result)
        if cancelled is not None and cancelled():
            return None
        return _rejoin_split_faces(geometry,world_points if datum else output_points,edge_ids,paired,original)
    wanted = (1, -1) if mode == 'split' else ((1,) if mode == 'positive' else (-1,))
    outputs = []
    for sign in wanted:
        clipped = _clip_side(faces, codes, edge_ids, output_points, len(points), sign, cancelled, labels=labels)
        if clipped is None:
            return None
        result, vertices, inherited = clipped
        clipped_count = result.triangle_count
        if fill:
            result = close_planar_cut(result, axis, offset, indexed_only=fill == INDEXED_FILL, cancelled=cancelled)
            if result is None:
                return None
        if datum:
            # A convex cap can append a central vertex. Its edges share the
            # exact same original or intersection vertices carried above.
            placed = np.vstack((world_points[vertices], origin + result.points[len(vertices):] @ basis.T))
            result = TriangleGeometry(placed.astype('<f8', copy=False).tobytes(), result.indices)
            report = diagnose_mesh(result)
            if (fill and report.issues or report.non_manifold_edges or report.inconsistent_edges
                    or report.degenerate_faces or report.duplicate_faces or report.coincident_vertices):
                raise ValueError('The cut produced invalid geometry. No mesh was added.')
        groups = b''
        if inherited is not None:
            if fill:
                inherited = np.r_[inherited, np.full(result.triangle_count - clipped_count, int(labels.max()) + 1,
                                                     dtype=np.uint32)]
            _, compact = np.unique(inherited, return_inverse=True)
            groups = compact.astype('<u4', copy=False).tobytes()
        outputs.append((sign, result, groups))
    return tuple(outputs)

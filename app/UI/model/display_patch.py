"""Transfer only the changed solids of a previously transferred display."""
import numpy as np
import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepTools import BRepTools
from OCP.Geom import Geom_Plane
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp
from OCP.TopLoc import TopLoc_Location
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape, TopTools_IndexedMapOfShape
from OCP.TopoDS import TopoDS

from UI.model.ModelConverter import CAD_NODE, CAD_SOURCE, DisplayMesh
from UI.model.display_splice import _assemble, _ranges, changed_group
from UI.model.unchanged_solids import _unchanged


def _stamp(mesh):
    return (mesh.GetMeshMTime(), int(mesh.field_data[CAD_SOURCE][0]), *(arr.GetMTime() for arr in (
        mesh.GetPointData().GetArray(CAD_NODE), mesh.GetPointData().GetArray('pyvistaOriginalPointIds'),
        mesh.GetCellData().GetArray('face_id'))))


def patch_source(part, mesh):
    """Only a complete, unfiltered display in native face order can be spliced."""
    try:
        if (mesh.field_data[CAD_SOURCE][0] != id(part) or 'vtkOriginalCellIds' in mesh.cell_data
                or mesh.n_cells != mesh.GetNumberOfPolys()
                or 'Normals' not in mesh.point_data or 'Normals' not in mesh.cell_data):
            return None
        # A burst of different distances uses the same canonical display.
        # Include the arrays' own timestamps: field changes need not move
        # GetMeshMTime(), and an obsolete face range would corrupt picking.
        key = _stamp(mesh)
        cached = getattr(mesh, '_extrusion_ranges', None)
        if cached is not None and cached[0] == key:
            return mesh, key, cached[1], cached[2]
        count = len(part.entities('Face'))
        bounds = np.array(_ranges(mesh, count))
        points, _, cells = bounds
        if cells[-1] == mesh.n_cells and np.all(np.diff(cells)) and np.all(np.diff(points)):
            mesh._extrusion_ranges = key, count, bounds
            return mesh, key, count, bounds
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, RuntimeError):
        pass
    return None


def split_new_body(part, mesh, stock):
    """Recover a New Body's two displays without remeshing either one."""
    previous = patch_source(part, mesh)
    if previous is None or not (match := _unchanged(part, stock)):
        return None
    source, mapping, changed, count, current = match
    if changed or len(source) != len(current) or len(source) >= count:
        return None
    _, stamp, _, bounds = previous
    added = [i for i in range(count) if i not in mapping]
    original = _assemble(stock, len(current), [(mesh, source, [mapping[i] for i in source], count)],
                         first_bounds=bounds)
    delta = _assemble(part, len(added), [(mesh, added, list(range(len(added))), count)], first_bounds=bounds)
    del delta.field_data[CAD_SOURCE]
    if stamp != _stamp(mesh):
        raise ValueError('The model changed during calculation.')
    return original, delta


def _matching_seams(group, fresh):
    """Verify the two edge discretizations wherever new and retained faces meet."""
    adjacent = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(group.wrapped, TopAbs_EDGE, TopAbs_FACE, adjacent)
    touched = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(fresh.wrapped, TopAbs_FACE, touched)
    for i in range(1, adjacent.Extent() + 1):
        pair = adjacent.FindFromIndex(i)
        if pair.Extent() != 2 or touched.Contains(pair.First()) == touched.Contains(pair.Last()):
            continue
        edge = TopoDS.Edge_s(adjacent.FindKey(i))
        polys = []
        for item in (pair.First(), pair.Last()):
            location = TopLoc_Location()
            tri = BRep_Tool.Triangulation_s(TopoDS.Face_s(item), location)
            if tri is None:
                return False
            poly = BRep_Tool.PolygonOnTriangulation_s(edge, tri, location)
            if poly is None or not poly.HasParameters():
                return False
            polys.append(poly)
        a, b = polys
        if a.NbNodes() != b.NbNodes() or any(
                a.Parameter(k) != b.Parameter(k) for k in range(1, a.NbNodes() + 1)):
            return False
    return True


def _face_patch(group, ids, mapping, current):
    # Identical native faces retain their original world placement,
    # orientation, UVs and split normals. Only mesh new boundary faces.
    retained = set(mapping.values())
    added = [i for i in ids if i not in retained]
    if not added or len(added) * 2 > len(ids):
        return None
    fresh = cad.Compound([cad.Face(TopoDS.Face_s(current[i])) for i in added])
    if not all(face.IsEqual(current[i]) for face, i in zip(fresh.entities('Face'), added, strict=True)):
        return None
    try:
        # A Boolean can leave a mix of already meshed faces and brand
        # new profiles. Triangulate long planar outlines separately with
        # the same guarded sampler used on first import. The ordinary pass
        # below still processes the rest and checks the shared boundaries.
        location = TopLoc_Location()
        profiles = []
        for i in added:
            face = TopoDS.Face_s(current[i])
            if (2 <= face.NbChildren() <= 8 and isinstance(BRep_Tool.Surface_s(face, location), Geom_Plane)
                    and BRep_Tool.Triangulations_s(face, location).IsEmpty()
                    and len(cad.Face(face).entities('Edge')) >= 128):
                profiles.append(cad.Face(face))
        if profiles:
            from UI.model.step_meshing import mesh_assembly
            subset = cad.Compound(profiles)
            mesh_assembly(subset.wrapped, subset.entities('Face'), .001, .05)
        delta = DisplayMesh(fresh).mesh
        if patch_source(fresh, delta) is not None and _matching_seams(group, fresh):
            return added, delta
    except (Standard_Failure, RuntimeError, TypeError, ValueError):
        pass
    # Do not let a partial triangulation suppress the normal complete mesh.
    BRepTools.Clean_s(fresh.wrapped)
    return None


def build_patch(old, part, *, reuse_faces=False):
    match = _unchanged(old, part)
    if not match:
        return None
    source, mapping, changed, count, current = match
    if not changed or len(source) < len(current) // 2:
        return None
    group, ids = changed_group(changed, current)
    if reuse_faces and len(mapping) > len(source):
        smaller = _face_patch(group, ids, mapping, current)
        if smaller is not None:
            ids, delta = smaller
            source = list(mapping)
            targets = list(mapping.values())
            if sorted(targets + ids) == list(range(len(current))):
                return dict(count=count, source=source, targets=targets, ids=ids), delta
    targets = [mapping[i] for i in source]
    if sorted(targets + ids) != list(range(len(current))):
        return None
    delta = DisplayMesh(group).mesh
    if patch_source(group, delta) is None:
        return None
    return dict(count=count, source=source, targets=targets, ids=ids), delta


def attach_patch(part, previous, patch, delta):
    mesh, stamp, count, bounds = previous
    source, targets, ids = patch['source'], patch['targets'], patch['ids']
    if (_stamp(mesh) != stamp or count != patch['count']
            or len(targets) + len(ids) != len(part.entities('Face'))):
        raise ValueError('The model changed during calculation.')
    result = _assemble(part, len(targets) + len(ids), [
        (mesh, source, targets, count),
        (delta, list(range(len(ids))), ids, len(ids))], first_bounds=bounds)
    if _stamp(mesh) != stamp:
        raise ValueError('The model changed during calculation.')
    return result

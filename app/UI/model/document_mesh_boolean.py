"""Boolean operations on proved, bounded triangle shells, returning native meshes."""
from dataclasses import dataclass, replace
from math import isclose

import build123d as cad
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Check, BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_faceted import _verified_shell, convert_faceted_mesh
from UI.model.document_mesh_tessellate import tessellate_solid_groups


MAX_BOOLEAN_SOURCE_TRIANGLES = 800
MAX_BOOLEAN_RESULT_TRIANGLES = 8_000
MAX_BOOLEAN_RESULT_SHELLS = 12
_BOOLEAN = {'union': BRepAlgoAPI_Fuse, 'subtract': BRepAlgoAPI_Cut, 'intersect': BRepAlgoAPI_Common}


@dataclass(frozen=True)
class MeshBooleanPart:
    geometry: TriangleGeometry
    face_groups: bytes
    volume: float


@dataclass(frozen=True)
class MeshBooleanResult:
    operation: str
    left_volume: float
    right_volume: float
    overlap_volume: float
    parts: tuple[MeshBooleanPart, ...]

    @property
    def output_volume(self):
        return sum(part.volume for part in self.parts)

    @property
    def triangle_count(self):
        return sum(part.geometry.triangle_count for part in self.parts)


def _translated(geometry, offset):
    if not np.any(offset):
        return geometry
    points = geometry.points + offset
    return TriangleGeometry(np.ascontiguousarray(points, dtype='<f8').tobytes(), geometry.indices)


def _operation(builder_type, a, b):
    # Boolean builders work on independently constructed temporary solids.
    # Do not set a fuzzy tolerance or modify live model / triangulation data.
    from OCP.TopTools import TopTools_ListOfShape
    args, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    args.Append(a.wrapped)
    tools.Append(b.wrapped)
    builder = builder_type()
    builder.SetArguments(args)
    builder.SetTools(tools)
    builder.SetNonDestructive(True)
    builder.SetRunParallel(False)
    builder.Build()
    if not builder.IsDone() or builder.Shape().IsNull():
        raise ValueError('The mesh Boolean did not complete successfully.')
    return cad.Part(builder.Shape())


def _checked_solids(output):
    solids = tuple(output.solids())
    if len(solids) > MAX_BOOLEAN_RESULT_SHELLS:
        raise ValueError('Mesh Boolean results support up to 12 separate closed bodies.')
    for solid in solids:
        try:
            if (not solid.is_valid or solid.volume <= 0. or len(solid.shells()) != 1
                    or any(face.geom_type != cad.GeomType.PLANE for face in solid.faces())
                    or not BRepAlgoAPI_Check(solid.wrapped, True, True).IsValid()):
                raise ValueError('Mesh Boolean produced an open, nested, or invalid solid.')
        except RuntimeError as exc:
            raise ValueError('Mesh Boolean produced an open, nested, or invalid solid.') from exc
    return solids


def _bounds_key(solid):
    box = solid.bounding_box()
    return tuple(box.min), tuple(box.max), solid.volume


def _convert_reviewed(mesh, offset, stopped):
    local = _translated(mesh.geometry, offset)
    solid = convert_faceted_mesh(local, cancelled=stopped)
    if solid is None:
        return None
    # A tag visible in a source mesh cannot survive unrelated intersections
    # unchanged. Output grouping is rebuilt from the actual Boolean faces.
    return solid


def _check_volume(actual, expected, scale, *, relative):
    if not isclose(actual, expected, abs_tol=max(scale * 1.e-10, 1.e-15), rel_tol=relative):
        raise ValueError('The mesh Boolean volume could not be verified against its inputs.')


def mesh_boolean(left, right, operation, *, cancelled=None):
    if not isinstance(operation, str) or operation not in _BOOLEAN:
        raise ValueError('Choose Union, Subtract, or Intersect for the mesh Boolean.')
    if left.identity == right.identity:
        raise ValueError('Select two different mesh bodies.')
    if left.attachment is not None or right.attachment is not None:
        raise ValueError('Resolve both mesh bodies to world coordinates before the Boolean.')
    if any(not 4 <= asset.geometry.triangle_count <= MAX_BOOLEAN_SOURCE_TRIANGLES for asset in (left, right)):
        raise ValueError('Mesh Boolean supports 4–800 triangles per input body.')
    stopped = cancelled or (lambda: False)
    if stopped():
        return None
    # Keep OCC and the 7-decimal shared tessellation weld in a nearby chart.
    # Use a real referenced point rather than any unused import vertex.
    origin = left.geometry.points[left.geometry.faces[0, 0]].copy()
    a = _convert_reviewed(left, -origin, stopped)
    if a is None:
        return None
    b = _convert_reviewed(right, -origin, stopped)
    if b is None or stopped():
        return None
    initial = a.volume, b.volume
    scale = max(initial)
    common = _operation(BRepAlgoAPI_Common, a, b)
    overlap = sum(part.volume for part in _checked_solids(common))
    if overlap < 0. or overlap > min(initial) + max(scale * 1.e-8, 1.e-15):
        raise ValueError('The mesh Boolean volume could not be verified against its inputs.')
    if stopped():
        return None
    result = common if operation == 'intersect' else _operation(_BOOLEAN[operation], a, b)
    solids = tuple(sorted(_checked_solids(result), key=_bounds_key))
    if not solids:
        raise ValueError('The selected Boolean has no remaining closed volume.')
    expected = overlap if operation == 'intersect' else (
        sum(initial) - overlap if operation == 'union' else initial[0] - overlap)
    _check_volume(sum(solid.volume for solid in solids), expected, scale, relative=2.e-8)
    if operation == 'subtract' and isclose(expected, initial[0], abs_tol=0., rel_tol=1.e-10):
        raise ValueError('The tool does not remove any volume from the target mesh.')

    output, triangle_count = [], 0
    exact_part = cad.Part(list(solids))
    # OCC may reorder children when building a compound. Derive indices and
    # volumes from the same aggregate used by tessellate_solid_groups.
    for index, solid in enumerate(exact_part.solids()):
        if stopped():
            return None
        computed = tessellate_solid_groups(exact_part, index, 'standard', cancelled=stopped)
        if computed is None:
            return None
        geometry, labels = computed
        triangle_count += geometry.triangle_count
        if triangle_count > MAX_BOOLEAN_RESULT_TRIANGLES:
            raise ValueError('The mesh Boolean exceeds 8,000 output triangles.')
        # Independent indexed topology and signed volume checks after export
        # tessellation, before mapping from the local chart back to the scene.
        _, _, _, _, _, sealed_volume = _verified_shell(geometry)
        _check_volume(sealed_volume, solid.volume, scale, relative=8.e-7)
        world_geometry = _translated(geometry, origin)
        if np.any(~np.isfinite(world_geometry.points)):
            raise ValueError('The Boolean result exceeds the supported mesh coordinate range.')
        _, _, _, _, _, world_volume = _verified_shell(world_geometry)
        _check_volume(world_volume, solid.volume, scale, relative=4.e-6)
        output.append(MeshBooleanPart(world_geometry, labels, solid.volume))
    return None if stopped() else MeshBooleanResult(operation, *initial, overlap, tuple(output))

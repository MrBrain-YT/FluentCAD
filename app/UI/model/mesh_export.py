"""Prepare export meshes from independent copies, never the live display mesh."""

from dataclasses import dataclass
from math import isfinite, pi
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.StlAPI import StlAPI_Writer
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

from UI.model.body_appearance import DEFAULT_BODY_COLOR
from UI.model.mesh_export_quality import MAX_CONSTRAINED_TRIANGLES, constrain_triangles, quality_options
from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh, rectangular_quality_grid
from UI.model.mesh_orthogonal_quality import orthogonal_quality_grid
from UI.model.slicer_color_3mf import _mesh, write_slicer_color_3mf


# Absolute surface deviation (millimeters), normal deviation (degrees).
MESH_REFINEMENT = {'standard': (0.1, 15.0), 'high': (0.025, 5.0)}
MESH_SUFFIXES = {'stl-binary': '.stl', 'stl-ascii': '.stl', '3mf': '.3mf'}
MAX_PREVIEW_TRIANGLES = 1_000_000


@dataclass(frozen=True)
class MeshGeometry:
    points: np.ndarray
    facets: np.ndarray


@dataclass(frozen=True)
class MeshPreviewBody:
    body_index: int
    geometry_slot: int
    first_facet: int
    facet_count: int
    source_face_count: int

    def isolate(self, preview):
        geometry = preview[self.geometry_slot]
        if self.first_facet == 0 and self.facet_count == len(geometry.facets):
            return geometry
        facets = geometry.facets[self.first_facet:self.first_facet + self.facet_count]
        first, last = int(facets.min()), int(facets.max())
        return _geometry(geometry.points[first:last + 1], facets - first, dtype=geometry.points.dtype)


@dataclass(frozen=True)
class PreparedMesh:
    part: object
    key: tuple
    stl_shapes: tuple = ()
    stl_meshes: tuple = ()
    meshes_3mf: tuple = ()
    preview: tuple = ()
    triangle_count: int = 0
    source_face_count: int = 0
    preview_bodies: tuple[MeshPreviewBody, ...] = ()


def mesh_output_paths(path, body_indices, *, separate=False, format_name='stl-binary'):
    path = Path(path)
    suffix = MESH_SUFFIXES[format_name]
    if path.suffix.casefold() != suffix:
        path = path.with_suffix(suffix)
    if not separate:
        return (path,)
    return tuple(path.with_name(f'{path.stem}-body-{index + 1}{path.suffix}')
                 for index in body_indices)


def _request(part, body_indices, format_name, separate, deviation, normal_angle, max_edge_length, max_aspect_ratio):
    if format_name not in MESH_SUFFIXES:
        raise ValueError('Unsupported export format.')
    bodies = tuple(part.solids()) if part is not None else ()
    indices = tuple(body_indices)
    if not indices or any(type(index) is not int or not 0 <= index < len(bodies) for index in indices):
        raise ValueError('Select one or more valid solid bodies to export.')
    if not (type(deviation) in (float, int) and isfinite(deviation) and deviation >= 0.0001
            and type(normal_angle) in (float, int) and isfinite(normal_angle) and 0.1 <= normal_angle <= 90):
        raise ValueError('Surface deviation must be at least 0.0001 mm; normal deviation must be 0.1–90°.')
    quality = quality_options(max_edge_length, max_aspect_ratio)
    return bodies, (tuple(sorted(set(indices))), format_name, bool(separate), deviation, normal_angle, *quality)


def _groups(indices, separate):
    return tuple((index,) for index in indices) if separate else (indices,)


def _geometry(points, triangles, *, dtype):
    points = np.ascontiguousarray(points, dtype=dtype)
    triangles = np.ascontiguousarray(triangles, dtype=np.int64)
    if (points.ndim != 2 or points.shape[1] != 3 or not len(points) or not np.all(np.isfinite(points))
            or triangles.ndim != 2 or triangles.shape[1] != 3 or not len(triangles)
            or np.any(triangles < 0) or np.any(triangles >= len(points))):
        raise ValueError('The export contains an invalid or empty triangulation.')
    points.setflags(write=False)
    triangles.setflags(write=False)
    return MeshGeometry(points, triangles)


def _stl_triangulations(shape):
    faces = TopExp_Explorer(shape, TopAbs_FACE)
    while faces.More():
        face = TopoDS.Face_s(faces.Current())
        faces.Next()
        loc = TopLoc_Location()
        mesh = BRep_Tool.Triangulation_s(face, loc)
        if mesh is not None and mesh.NbTriangles():
            yield mesh, loc, face.Orientation() == TopAbs_REVERSED


def _stl_geometry(meshes, dtype):
    points, facets = [], []
    for mesh, loc, reversed_face in meshes:
        offset = len(points)
        transform = None if loc.IsIdentity() else loc.Transformation()
        for index in range(1, mesh.NbNodes() + 1):
            point = mesh.Node(index)
            if transform is not None:
                point.Transform(transform)
            points.append(point.Coord())
        for index in range(1, mesh.NbTriangles() + 1):
            a, b, c = (i - 1 + offset for i in mesh.Triangle(index).Get())
            facets.append((a, c, b) if reversed_face else (a, b, c))
    return _geometry(points, facets, dtype=dtype)


def _native_quality_fallback(solid, format_name, max_edge, max_aspect, budget, deviation, angle):
    from UI.model.mesh_prism_quality import concave_prism_quality_grid, convex_prism_quality_grid, ring_prism_quality_grid
    from UI.model.mesh_turned_quality import turned_quality_grid

    for method in (rectangular_quality_grid, orthogonal_quality_grid):
        try:
            return method(solid, format_name, max_edge, max_aspect, budget)
        except UnsupportedRectangularMesh:
            continue
    for method in (turned_quality_grid, convex_prism_quality_grid, concave_prism_quality_grid, ring_prism_quality_grid):
        try:
            return method(solid, format_name, max_edge, max_aspect, budget, deviation, angle)
        except UnsupportedRectangularMesh:
            continue
    raise UnsupportedRectangularMesh('No reviewed native grid fits this solid and its quality limits.')


def prepare_mesh(part, body_indices, *, format_name='stl-binary', separate=False,
                 deviation=0.1, normal_angle=15.0, include_preview=False, max_edge_length=None, max_aspect_ratio=None):
    """Return reusable export data. An opt-in preview adds no IO or CAD edits."""
    bodies, key = _request(part, body_indices, format_name, separate, deviation, normal_angle,
                           max_edge_length, max_aspect_ratio)
    indices = key[0]
    faces_by_body = {index: len(bodies[index].faces()) for index in indices} if include_preview else {}
    source_faces = sum(faces_by_body.values())
    angle = normal_angle * pi / 180
    constrained = max_edge_length is not None or max_aspect_ratio is not None
    if format_name == '3mf' or constrained:
        count = 0
        meshes = []
        for index in indices:
            copy = cad.Solid(BRepBuilderAPI_Copy(bodies[index].wrapped, True, False).Shape())
            if format_name == '3mf':
                points, triangles = _mesh(copy, deviation=deviation, normal_angle=angle)
            else:
                tessellation = BRepMesh_IncrementalMesh(copy.wrapped, deviation, False, angle, True)
                if not tessellation.IsDone():
                    raise ValueError('Could not mesh the selected solids.')
                native = _stl_geometry(_stl_triangulations(copy.wrapped), np.float64)
                points, triangles = native.points, native.facets
            dtype = np.float64
            if constrained:
                native = _geometry(points, triangles, dtype=np.float64)
                try:
                    points, triangles = constrain_triangles(native.points, native.facets, format_name,
                                                           max_edge_length, max_aspect_ratio,
                                                           MAX_CONSTRAINED_TRIANGLES - count)
                except ValueError as original:
                    if max_aspect_ratio is None or not str(original).startswith('Aspect ratio limit exceeded'):
                        raise
                    try:
                        points, triangles = _native_quality_fallback(
                            copy, format_name, max_edge_length, max_aspect_ratio,
                            MAX_CONSTRAINED_TRIANGLES - count, deviation, angle)
                    except UnsupportedRectangularMesh:
                        raise original from None
                dtype = points.dtype
            count += len(triangles)
            if include_preview and count > MAX_PREVIEW_TRIANGLES:
                raise ValueError('Too many triangles for the interactive preview. You can still save the mesh.')
            meshes.append(_geometry(points, triangles, dtype=dtype))
        meshes = tuple(meshes)
        return PreparedMesh(part, key, stl_meshes=meshes if format_name != '3mf' else (),
                            meshes_3mf=meshes if format_name == '3mf' else (),
                            preview=meshes if include_preview else (), triangle_count=count,
                            source_face_count=source_faces,
                            preview_bodies=tuple(MeshPreviewBody(index, slot, 0, len(mesh.facets), faces_by_body[index])
                                                 for slot, (index, mesh) in enumerate(zip(indices, meshes, strict=True)))
                            if include_preview else ())

    shapes, preview, witnesses, count = [], [], [], 0
    for group in _groups(indices, separate):
        exact = bodies[group[0]] if len(group) == 1 else cad.Compound([bodies[index] for index in group])
        copier = BRepBuilderAPI_Copy(exact.wrapped, True, False)
        copy = copier.Shape()
        tessellation = BRepMesh_IncrementalMesh(copy, deviation, False, angle, True)
        if not tessellation.IsDone():
            raise ValueError('Could not mesh the selected solids.')
        shapes.append(copy)
        if include_preview:
            slot = len(preview)
            combined = []
            offset = 0
            explorer = TopExp_Explorer(copy, TopAbs_SOLID)
            for index in group:
                # The copy history witnesses the exact prepared occurrence, not
                # a label, bounding box, or another independent tessellation.
                if not explorer.More() or not explorer.Current().IsEqual(copier.ModifiedShape(bodies[index].wrapped)):
                    raise ValueError('Could not identify the prepared body for mesh inspection.')
                meshes = tuple(_stl_triangulations(explorer.Current()))
                explorer.Next()
                size = sum(mesh.NbTriangles() for mesh, _, _ in meshes)
                if not size:
                    raise ValueError('A selected body has no export triangles.')
                count += size
                if count > MAX_PREVIEW_TRIANGLES:
                    raise ValueError('Too many triangles for the interactive preview. You can still save the mesh.')
                witnesses.append(MeshPreviewBody(index, slot, offset, size, faces_by_body[index]))
                offset += size
                combined.extend(meshes)
            if explorer.More():
                raise ValueError('Could not identify the prepared body for mesh inspection.')
            preview.append(_stl_geometry(combined, np.float32 if format_name == 'stl-binary' else np.float64))
    return PreparedMesh(part, key, stl_shapes=tuple(shapes), preview=tuple(preview), triangle_count=count,
                        source_face_count=source_faces, preview_bodies=tuple(witnesses))


def _write_constrained_stl(target, meshes, *, ascii_mode):
    with target.open('wb') as stream:
        if ascii_mode:
            stream.write(b'solid FluentCAD\n')
        else:
            stream.write(b'FluentCAD'.ljust(80, b' '))
            stream.write(struct.pack('<I', sum(len(mesh.facets) for mesh in meshes)))
        for geometry in meshes:
            for start in range(0, len(geometry.facets), 16384):
                triangles = geometry.points[geometry.facets[start:start + 16384]].astype(np.float64, copy=False)
                a, b, c = triangles.transpose(1, 0, 2)
                normals = np.cross(b - a, c - a)
                normals /= np.linalg.norm(normals, axis=1)[:, None]
                if ascii_mode:
                    template = ('  facet normal %.17g %.17g %.17g\n    outer loop\n'
                                + '      vertex %.17g %.17g %.17g\n' * 3 + '    endloop\n  endfacet\n')
                    encoded = ''.join(template % (*normal, *triangle.reshape(-1))
                                      for normal, triangle in zip(normals, triangles, strict=True))
                    stream.write(encoded.encode('ascii'))
                else:
                    records = np.zeros(len(triangles), dtype=[('values', '<f4', (12,)), ('attribute', '<u2')])
                    records['values'][:, :3] = normals
                    records['values'][:, 3:] = triangles.reshape(-1, 9)
                    stream.write(records.tobytes())
        if ascii_mode:
            stream.write(b'endsolid FluentCAD\n')


def save_mesh(part, path, body_indices, *, format_name='stl-binary', separate=False,
              deviation=0.1, normal_angle=15.0, names=(), colors=None, prepared=None,
              max_edge_length=None, max_aspect_ratio=None, before_replace=None):
    """Export the chosen solids at their world placement in model millimeters."""
    if prepared is None:
        prepared = prepare_mesh(part, body_indices, format_name=format_name, separate=separate,
                                deviation=deviation, normal_angle=normal_angle,
                                max_edge_length=max_edge_length, max_aspect_ratio=max_aspect_ratio)
    else:
        _, key = _request(part, body_indices, format_name, separate, deviation, normal_angle,
                          max_edge_length, max_aspect_ratio)
        if not isinstance(prepared, PreparedMesh) or prepared.part is not part or prepared.key != key:
            raise ValueError('The preview is stale; prepare the current export settings again.')
    indices = prepared.key[0]
    paths = mesh_output_paths(path, indices, separate=separate, format_name=format_name)
    colors = colors or {}
    indexed_meshes = prepared.meshes_3mf or prepared.stl_meshes
    meshes = dict(zip(indices, indexed_meshes, strict=True)) if indexed_meshes else {}
    # Stage all IO before replacing requested destinations.
    with TemporaryDirectory(prefix='.fluentcad-mesh-', dir=paths[0].parent) as directory:
        staged = []
        for ordinal, (output, group) in enumerate(zip(paths, _groups(indices, separate), strict=True)):
            target = Path(directory) / output.name
            if format_name == '3mf':
                records = tuple((index, names[index] if index < len(names) else f'Body {index + 1}',
                                 colors.get(index, DEFAULT_BODY_COLOR)) for index in group)

                def tessellate(index):
                    mesh = meshes[index]
                    return mesh.points, mesh.facets

                write_slicer_color_3mf(target, records, output.stem, vendor=None, bed_placement=False, tessellate=tessellate)
            elif prepared.stl_meshes:
                _write_constrained_stl(target, tuple(meshes[index] for index in group), ascii_mode=format_name == 'stl-ascii')
            else:
                writer = StlAPI_Writer()
                writer.ASCIIMode = format_name == 'stl-ascii'
                if not writer.Write(prepared.stl_shapes[ordinal], str(target)):
                    raise OSError(f'Could not write {output.name}.')
            staged.append(target)
        if before_replace is not None:
            before_replace()
        for temporary, output in zip(staged, paths, strict=True):
            temporary.replace(output)
    return paths

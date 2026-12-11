"""Mesh export from independent B-rep copies, never the active display mesh."""

from functools import partial
from math import isfinite, pi
from pathlib import Path
from tempfile import TemporaryDirectory

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.StlAPI import StlAPI_Writer

from UI.model.body_appearance import DEFAULT_BODY_COLOR
from UI.model.slicer_color_3mf import _mesh, write_slicer_color_3mf


# Absolute surface deviation (millimeters), normal deviation (degrees).
MESH_REFINEMENT = {'standard': (0.1, 15.0), 'high': (0.025, 5.0)}
MESH_SUFFIXES = {'stl-binary': '.stl', 'stl-ascii': '.stl', '3mf': '.3mf'}


def mesh_output_paths(path, body_indices, *, separate=False, format_name='stl-binary'):
    path = Path(path)
    suffix = MESH_SUFFIXES[format_name]
    if path.suffix.casefold() != suffix:
        path = path.with_suffix(suffix)
    if not separate:
        return (path,)
    return tuple(path.with_name(f'{path.stem}-body-{index + 1}{path.suffix}')
                 for index in body_indices)


def save_mesh(part, path, body_indices, *, format_name='stl-binary', separate=False,
              deviation=0.1, normal_angle=15.0, names=(), colors=None):
    """Export the chosen solids at their world placement in model millimeters."""
    if format_name not in MESH_SUFFIXES:
        raise ValueError('Unsupported export format.')
    bodies = tuple(part.solids()) if part is not None else ()
    indices = tuple(body_indices)
    if not indices or any(type(index) is not int or not 0 <= index < len(bodies) for index in indices):
        raise ValueError('Select one or more valid solid bodies to export.')
    indices = tuple(sorted(set(indices)))
    if not (isfinite(deviation) and deviation >= 0.0001 and isfinite(normal_angle)
            and 0.1 <= normal_angle <= 90):
        raise ValueError('Surface deviation must be at least 0.0001 mm; normal deviation must be 0.1–90°.')
    angle = normal_angle * pi / 180
    groups = ((index,) for index in indices) if separate else (indices,)
    paths = mesh_output_paths(path, indices, separate=separate, format_name=format_name)
    colors = colors or {}
    # Stage all geometry/IO before replacing requested destinations. A failed
    # tessellation does not overwrite existing exports or leave partial files.
    with TemporaryDirectory(prefix='.fluentcad-mesh-', dir=paths[0].parent) as directory:
        staged = []
        for output, group in zip(paths, groups, strict=True):
            target = Path(directory) / output.name
            if format_name == '3mf':
                records = tuple(
                    (cad.Solid(BRepBuilderAPI_Copy(bodies[index].wrapped, True, False).Shape()),
                     names[index] if index < len(names) else f'Body {index + 1}',
                     colors.get(index, DEFAULT_BODY_COLOR))
                    for index in group)
                write_slicer_color_3mf(target, records, output.stem, vendor=None, bed_placement=False,
                                       tessellate=partial(_mesh, deviation=deviation, normal_angle=angle))
            else:
                exact = bodies[group[0]] if len(group) == 1 else cad.Compound([bodies[index] for index in group])
                copy = BRepBuilderAPI_Copy(exact.wrapped, True, False).Shape()
                tessellation = BRepMesh_IncrementalMesh(copy, deviation, False, angle, True)
                if not tessellation.IsDone():
                    raise ValueError(f'Could not mesh {output.name}.')
                writer = StlAPI_Writer()
                writer.ASCIIMode = format_name == 'stl-ascii'
                if not writer.Write(copy, str(target)):
                    raise OSError(f'Could not write {output.name}.')
            staged.append(target)
        for temporary, output in zip(staged, paths, strict=True):
            temporary.replace(output)
    return paths

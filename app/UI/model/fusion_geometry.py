"""Turn one local Fusion download into an independent, verified native project."""
from math import inf, isclose
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import ezdxf

from UI.model.document_mesh import MAX_INPUT_BYTES, read_mesh_data
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_sync import _publish_new
from UI.model.legacy_conversion import encode_body
from UI.model.portable_project import MAX_PROJECT_BYTES, _read_local
from UI.model.shared_mesh_import import SHARED_MESH_SUFFIXES
from UI.model.shared_project_folder import SharedProjectFolder
from UI.model.shared_step_import import MAX_SHARED_STEP_BYTES, review_shared_step
from UI.model.sketch_dxf import import_sketch_dxf
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_operations import import_iges_body
from UI.model.solid_topology import has_closed_edges


_STEP = ('.step', '.stp')
SUPPORTED = frozenset((*_STEP, '.iges', '.igs', *SHARED_MESH_SUFFIXES, '.dxf'))


def _sketch(path):
    try:
        drawing = ezdxf.readfile(path)
    except (OSError, ezdxf.DXFError) as exc:
        raise ValueError('Unable to read the DXF file.') from exc
    if any(block.block.is_xref or block.block.is_xref_overlay for block in drawing.blocks):
        raise ValueError('Linked DXF drawings are not supported.')
    params = import_sketch_dxf(drawing)
    plane = Feature.create('DXF Plane', 'datum_plane', {'normal': [0, 0, 1], 'x_dir': [1, 0, 0]})
    sketch = Feature.create('Import DXF', 'planar_sketch', params, plane.id)
    return FeatureGraph([plane, sketch])


def _solid(path):
    if path.suffix in _STEP:
        # The shared importer uses STEPControl.ReadStream. XCAF assembly
        # import can resolve referenced documents from the local filesystem.
        review = review_shared_step(path, SharedProjectFolder.from_path(path.parent))
        title, brep, count = 'Import STEP', review.body_brep, review.body_count
    else:
        part = import_iges_body(path)
        title, brep, count = 'Import IGES', encode_body(part), len(part.solids())
    return verified_import_graph(title, brep, count)


def verified_import_graph(title, brep, count):
    graph = FeatureGraph([Feature.create(title, 'frozen_body', {'brep': brep})])
    bodies = graph.latest_solid.solids()
    if (not bodies or len(bodies) != count
            or any(not has_closed_edges(body) or not 0 < body.volume < inf for body in bodies)):
        raise ValueError('The imported model does not contain valid closed solid bodies.')
    return graph


def _geometry(source, work):
    suffix = source.suffix.lower()
    if suffix in SHARED_MESH_SUFFIXES:
        data, _ = _read_local(source, MAX_INPUT_BYTES)
        mesh = read_mesh_data(data, 'Mesh' + suffix, units='mm', group_colors=suffix == '.3mf')
        return None, (mesh,)

    # Give file-based readers a fixed name in an otherwise empty directory.
    data, _ = _read_local(source, MAX_SHARED_STEP_BYTES if suffix in _STEP else MAX_PROJECT_BYTES)
    local = work / ('geometry' + suffix)
    with local.open('xb') as stream:
        stream.write(data)
    del data
    return (_sketch(local) if suffix == '.dxf' else _solid(local)), ()


def _verify(path, graph, meshes):
    current, _, _, history, units, restored = load_snapshot(
        path, include_feature_graph=True, include_units=True, include_meshes=True)
    expected_features = graph.features if graph is not None else ()
    saved_features = history.features if history is not None else ()
    if units != 'mm' or restored != meshes or saved_features != expected_features:
        raise ValueError('The geometry did not survive conversion to a FluentCAD project.')
    # Also check the standalone BREP, stored separately from the feature graph.
    part = graph.latest_solid if graph is not None else None
    before = part.solids() if part is not None else ()
    after = current.solids() if current is not None else ()
    if len(before) != len(after) or any(not isclose(a.volume, b.volume) for a, b in zip(before, after)):
        raise ValueError('The solid bodies changed during conversion to a FluentCAD project.')


def convert(source: Path, target: Path) -> None:
    """Import in world coordinates, assuming millimeters for unitless files."""
    source, target = Path(source).absolute(), Path(target).absolute()
    if source.suffix.lower() not in SUPPORTED:
        raise ValueError('Unsupported Fusion geometry format.')
    if target.suffix.lower() != '.fcad' or ':' in target.name:
        raise ValueError('Choose a new .fcad project file.')
    if os.path.lexists(target):
        raise FileExistsError('The destination project already exists.')

    with TemporaryDirectory(dir=target.parent, prefix='.fusion-') as folder:
        work = Path(folder)
        graph, meshes = _geometry(source, work)
        staged = work / 'project.fcad'
        part = graph.latest_solid if graph is not None else None
        save_snapshot(staged, part, [], [], feature_graph=graph, meshes=meshes, units='mm')
        _verify(staged, graph, meshes)
        _publish_new(staged, target)

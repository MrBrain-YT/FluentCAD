"""Non-destructive exact STEP and color-preserving 3MF export for slicers."""
from collections import Counter
from pathlib import Path
from tempfile import mkdtemp

import build123d as cad
from OCP.Quantity import Quantity_Color, Quantity_ColorRGBA, Quantity_TOC_sRGB

from UI.model.body_appearance import DEFAULT_BODY_COLOR, resolve_body_appearances
from UI.model.body_visibility import describe_body, resolve_body_reference
from UI.model.export import export_body
from UI.model.slicer_color_3mf import write_slicer_color_3mf
from UI.model.snapshot import load_slicer_snapshot


def project_paths(paths):
    """Only accept local project files selected by the user."""
    unique = []
    for value in paths:
        path = Path(value)
        if path.suffix.casefold() == '.fcad' and path.is_file():
            path = path.resolve()
            if path not in unique:
                unique.append(path)
    return tuple(unique)


def _body_key(body):
    desc = describe_body(body)
    return (desc['faces'], desc['edges'], round(desc['volume'], 6),
            *(round(value, 6) for value in (*desc['center'], *desc['size'])))


def _saved_body_ids(part, graph):
    bodies = list(part.solids())
    if not graph or graph.latest_solid_id is None:
        return [None] * len(bodies)
    source_id = graph.latest_solid_id
    source = graph.results[source_id].solids()
    source_ids = graph.body_names.get(source_id, ())
    lookup = {}
    for body, identity in zip(source, source_ids):
        key = _body_key(body)
        lookup[key] = identity if key not in lookup else None
    keys = [_body_key(body) for body in bodies]
    duplicates = {key for key, count in Counter(keys).items() if count > 1}
    return [lookup.get(key) if key not in duplicates else None for key in keys]


def _body_records(solid, appearances, labels, ids):
    bodies = list(solid.solids())
    # Geometric references are often present for every color and label.
    # Measure each solid once, rather than recalculating OCCT bounds,
    # topology and volume for every appearance-to-body comparison.
    need_geometry = any(isinstance(entry['body'], dict) for entry in appearances) or any(
        'reference' in entry for entry in labels)
    descriptions = tuple(describe_body(body) for body in bodies) if need_geometry else None
    colors = resolve_body_appearances(appearances, bodies, ids, descriptions=descriptions)
    indices = {}
    for entry in labels:
        if 'id' in entry:
            if ids.count(entry['id']) != 1:
                continue
            index = ids.index(entry['id'])
        else:
            try:
                index = resolve_body_reference(entry['reference'], bodies, descriptions=descriptions)
            except ValueError:
                continue
        indices[index] = entry['name']
    return tuple((body, indices.get(index, f'Body {index + 1}'), colors.get(index))
                 for index, body in enumerate(bodies))


def _snapshot_model(project, include_appearance):
    paths = project_paths((project,))
    if not paths:
        raise ValueError('Choose an existing .fcad project.')
    path = paths[0]
    solid, appearances, labels, graph = load_slicer_snapshot(path, include_appearance=include_appearance)
    ids = _saved_body_ids(solid, graph) if graph is not None else []
    return solid, path.stem, appearances, labels, ids


def _export(*, project=None, solid=None, name='FluentCAD', export_root=None,
            appearances=(), labels=(), body_ids=(), vendor=None, mode='color'):
    if mode not in ('step', 'color'):
        raise ValueError('Unknown slicer transfer format.')
    if project is not None:
        solid, name, appearances, labels, body_ids = _snapshot_model(project, include_appearance=mode == 'color')
    if solid is None or not solid.solids():
        raise ValueError('Create and finish a solid body before sending a model to a slicer.')
    records = _body_records(solid, appearances, labels, list(body_ids)) if mode == 'color' else ()
    if export_root is not None:
        export_root = Path(export_root)
        export_root.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(prefix='fluentcad-print-', dir=export_root))
    name = ''.join(c if c.isalnum() or c in '-_ ' else '_' for c in name).strip()[:100] or 'FluentCAD'
    try:
        # Keep STEP as the exact CAD companion; sol ids/appearance are
        # applied only to these new wrappers, never to the live model.
        has_colors = any(color for _, _, color in records)
        exact = solid
        if mode == 'step':
            # Strip Python/XCAF appearance wrappers without rebuilding or
            # tessellating the geometry.
            exact = cad.Compound(solid.wrapped) if isinstance(solid, cad.Compound) else cad.Solid(solid.wrapped)
        if records and (has_colors or labels):
            children = []
            for body, label, color in records:
                child = cad.Solid(body.wrapped, label=label)
                if color:
                    rgb = (int(color[offset:offset+2], 16) / 255 for offset in (1, 3, 5))
                    child.color = cad.Color(Quantity_ColorRGBA(Quantity_Color(*rgb, Quantity_TOC_sRGB), 1.0))
                children.append(child)
            exact = cad.Compound(label=name, children=children)
        step = export_body(exact, directory / f'{name}.stp', 'step')
        if not has_colors or vendor is None:
            return step
        # Send only the colored model; its sibling STEP is available for
        # precise interchange or slicers that ignore 3MF color information.
        suffix = '.published.3mf' if vendor == 'orca' else '.3mf'
        colors = tuple((body, label, color or DEFAULT_BODY_COLOR) for body, label, color in records)
        return write_slicer_color_3mf(directory / (name + suffix), colors, name, vendor=vendor)
    except Exception:
        for path in directory.iterdir():
            path.unlink()
        directory.rmdir()
        raise


def export_slicer_step(**kwargs):
    return _export(**kwargs)


def export_slicer_transfer(*, vendor='orca', **kwargs):
    return _export(vendor=vendor, **kwargs)

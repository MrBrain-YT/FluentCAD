"""Non-destructive export of a CAD snapshot for importing in an external slicer."""
from pathlib import Path
from tempfile import mkdtemp

from UI.model.export import export_body
from UI.model.snapshot import load_snapshot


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


def export_slicer_step(*, project=None, solid=None, name='FluentCAD', export_root=None):
    if project is not None:
        paths = project_paths((project,))
        if not paths:
            raise ValueError('Choose an existing .fcad project.')
        path = paths[0]
        solid, _, _ = load_snapshot(path)
        name = path.stem
    if solid is None or not solid.solids():
        raise ValueError('Create and finish a solid body before sending a model to a slicer.')
    # Never overwrite the source project, another export, or a previous plate.
    if export_root is not None:
        export_root = Path(export_root)
        export_root.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(prefix='fluentcad-print-', dir=export_root))
    name = ''.join(c if c.isalnum() or c in '-_ ' else '_' for c in name).strip()[:100] or 'FluentCAD'
    try:
        return export_body(solid, directory / f'{name}.stp', 'step')
    except Exception:
        for path in directory.iterdir():
            path.unlink()
        directory.rmdir()
        raise

"""Export solid geometry, retaining CAD geometry in STEP."""
from pathlib import Path
import build123d as cad


def export_body(part, path, format_name):
    if part is None or not part.solids():
        raise ValueError('Create a solid body before exporting.')
    path = Path(path)
    if format_name == 'step':
        success = cad.export_step(part, path)
    elif format_name == 'stl':
        success = cad.export_stl(part, path)
    else:
        raise ValueError('Unsupported export format.')
    if not success:
        raise OSError('The model could not be exported.')
    return path


def step_output_path(path):
    path = Path(path)
    return path if path.suffix.casefold() in {'.step', '.stp'} else path.with_suffix('.step')


def save_step_solids(part, path, indices, *, before_replace=None):
    """Write standalone world-space BRep solids, then publish the staged STEP."""
    from tempfile import TemporaryDirectory

    solids = tuple(part.solids()) if part is not None else ()
    selected = tuple(indices)
    if (not selected or any(type(i) is not int or not 0 <= i < len(solids) for i in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError('Choose valid solid bodies to export.')
    # Construct only from the solid occurrences being exchanged. No history,
    # sketches, scene mesh, construction geometry, or source metadata travels.
    bodies = tuple(solids[i] for i in selected)
    exact = bodies[0] if len(bodies) == 1 else cad.Compound(list(bodies))
    path = step_output_path(path)
    with TemporaryDirectory(prefix='.fluentcad-step-', dir=path.parent) as directory:
        staged = Path(directory) / path.name
        export_body(exact, staged, 'step')
        if not staged.is_file() or not staged.stat().st_size:
            raise OSError('The STEP writer did not produce a file.')
        if before_replace is not None:
            before_replace()
        staged.replace(path)
    return path

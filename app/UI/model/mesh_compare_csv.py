"""Save reviewed mesh comparison measurements without modifying the project."""
import csv
from pathlib import Path
from tempfile import NamedTemporaryFile

from UI.model.document_mesh_compare import MeshComparison


def _safe_label(value):
    # Text explicitly entered as a mesh name must not become a spreadsheet
    # formula when the report is opened in another application.
    if value.lstrip().startswith(('=', '+', '-', '@')) or value.startswith(('\t', '\r', '\n')):
        return "'" + value
    return value


def mesh_comparison_csv_path(path):
    result = Path(path).absolute()
    return result if result.suffix.casefold() == '.csv' else result.with_suffix('.csv')


def save_mesh_comparison_csv(path, report, left, right, *, before_replace=None):
    if (not isinstance(report, MeshComparison) or (report.left_id, report.right_id) != (left.identity, right.identity)):
        raise ValueError('The comparison does not match the reviewed mesh bodies.')
    destination = mesh_comparison_csv_path(path)
    temporary = None
    try:
        with NamedTemporaryFile('w', encoding='utf-8-sig', newline='', delete=False,
                                prefix='.fluentcad-mesh-compare-', suffix='.tmp', dir=destination.parent) as stream:
            temporary = Path(stream.name)
            writer = csv.writer(stream, lineterminator='\n')
            writer.writerow(('comparison status', report.status))
            writer.writerow(('tolerance mm', format(report.tolerance_mm, '.17g')))
            writer.writerow(('direction', 'source mesh', 'target mesh', 'lower bound mm', 'upper bound mm',
                             'samples evaluated', 'cells subdivided', 'source triangle', 'target triangle',
                             'source X mm', 'source Y mm', 'source Z mm', 'target X mm', 'target Y mm',
                             'target Z mm', 'point distance mm'))
            for title, source, target, row in (
                    ('forward', left, right, report.forward), ('reverse', right, left, report.reverse)):
                witness = row.witness
                coordinates = (*witness.source_position, *witness.target_position, witness.measured_mm)
                writer.writerow((title, _safe_label(source.name), _safe_label(target.name),
                                 format(row.lower_mm, '.17g'), format(row.upper_mm, '.17g'),
                                 row.samples, row.subdivisions, witness.source_face + 1, witness.target_face + 1,
                                 *(format(value, '.17g') for value in coordinates)))
                # Keep the heat map values independently auditable. They are
                # samples per original triangle, not certified maxima on it.
            writer.writerow(())
            writer.writerow(('direction', 'source triangle', 'maximum sampled distance mm'))
            for title, row in (('forward', report.forward), ('reverse', report.reverse)):
                writer.writerows((title, i, format(value, '.17g'))
                                 for i, value in enumerate(row.face_samples, start=1))
        if before_replace is not None:
            before_replace()
        temporary.replace(destination)
        return destination
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

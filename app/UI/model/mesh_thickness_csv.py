"""Save reviewed per-face chord measurements as plain tabular data."""
import csv
from tempfile import NamedTemporaryFile
from pathlib import Path

from UI.model.document_mesh_thickness import MeshThickness
from UI.model.mesh_compare_csv import _safe_label, mesh_comparison_csv_path


def save_mesh_thickness_csv(path, report, source, *, before_replace=None):
    if not isinstance(report, MeshThickness) or report.identity != source.identity:
        raise ValueError('The thickness report does not match the reviewed mesh.')
    destination = mesh_comparison_csv_path(path)
    temporary = None
    try:
        with NamedTemporaryFile('w', encoding='utf-8-sig', newline='', delete=False,
                                prefix='.fluentcad-wall-thickness-', suffix='.tmp', dir=destination.parent) as stream:
            temporary = Path(stream.name)
            writer = csv.writer(stream, lineterminator='\n')
            writer.writerow(('mesh', _safe_label(source.name)))
            writer.writerow(('minimum chord mm', format(report.minimum_mm, '.17g')))
            writer.writerow(('face group', 'all' if report.group is None else report.group + 1))
            writer.writerow(('source triangle', 'status', 'chord length mm', 'source X mm', 'source Y mm',
                             'source Z mm', 'exit triangle', 'exit X mm', 'exit Y mm', 'exit Z mm'))
            for sample in report.samples:
                if sample.status == 'not_sampled':
                    continue
                chord = '' if sample.chord_mm is None else format(sample.chord_mm, '.17g')
                exit_face = '' if sample.other_face is None else sample.other_face + 1
                exit_point = ('', '', '') if sample.other_point is None else map(
                    lambda value: format(value, '.17g'), sample.other_point)
                writer.writerow((sample.face + 1, sample.status, chord,
                                 *(format(value, '.17g') for value in sample.center), exit_face, *exit_point))
        if before_replace is not None:
            before_replace()
        temporary.replace(destination)
        return destination
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

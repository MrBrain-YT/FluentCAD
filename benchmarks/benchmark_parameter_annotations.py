"""Measure CPU time to edit comments in the actual Qt parameter table."""
import argparse
import importlib.util
from pathlib import Path
import statistics
import sys
import time
from types import SimpleNamespace

from PySide6 import QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.parameter_table import COMMENT, NAME, ParametersDialog
from UI.model.feature_graph import Feature, FeatureGraph


def run(dialog_type, window, graph, edits):
    panel = dialog_type(SimpleNamespace(window=window), graph)
    row = next(row for row in range(panel.table.rowCount())
               if panel.table.item(row, NAME).text() == 'scale')
    cell = panel.table.item(row, COMMENT)
    samples = []
    for i in range(edits):
        start = time.perf_counter_ns()
        cell.setText(f'Review note {i}')
        samples.append((time.perf_counter_ns() - start) / 1e6)
        assert panel.parameters.annotations['scale']['comment'] == f'Review note {i}'
        assert dict(panel.parameters) == dict(graph.parameters)
    panel.close()
    panel.deleteLater()
    return statistics.median(samples)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, help='Previous parameter_table.py')
    parser.add_argument('--rows', type=int, default=400)
    parser.add_argument('--features', type=int, default=100)
    parser.add_argument('--edits', type=int, default=30)
    args = parser.parse_args()
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = QtWidgets.QMainWindow()
    values = {'scale': 2, **{f'length{i}': f'scale * ({i} + 1) / 3' for i in range(args.rows - 1)}}
    features = [Feature.create(f'Datum {i}', 'datum_plane', {'origin': [f'length{i}', 0., 0.]})
                for i in range(min(args.features, args.rows - 1))]
    graph = FeatureGraph(features, values)
    print(f'{len(values)} parameters, {len(features)} existing features, {args.edits} Qt edits per pass')
    if args.baseline:
        spec = importlib.util.spec_from_file_location('parameter_table_baseline', args.baseline)
        old = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(old)
        print(f'Baseline: {run(old.ParametersDialog, window, graph, args.edits):.3f} ms per edit (median)')
    print(f'Current: {run(ParametersDialog, window, graph, args.edits):.3f} ms per edit (median)')

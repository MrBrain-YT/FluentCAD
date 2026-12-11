"""Measure FluentCAD's document-open CPU path with viewport drawing suppressed.

Run on the application environment. Use --app-root from another checkout to
compare against a baseline with the exact same saved file. This is not a GPU
benchmark or a measurement of time to the first presented frame.
"""
import argparse
from collections import Counter
import hashlib
import os
from pathlib import Path
import sys
import tempfile
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]


def measure(path, scratch):
    import build123d as cad
    import numpy as np
    from PySide6 import QtCore, QtWidgets
    from UI.main.content import LayoutManager

    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.IniFormat)
    QtCore.QSettings.setPath(QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, str(scratch))
    app = QtWidgets.QApplication([])
    app.setStyle('Fusion')
    window = QtWidgets.QMainWindow()
    central = QtWidgets.QWidget()
    ui = LayoutManager(window, central)
    window.setCentralWidget(central)
    window.resize(1152, 768)
    ui.recovery.directory = scratch / 'recovery'
    ui.recovery.timer.stop()
    plotter = ui.plotter
    plotter.render_timer.stop()
    plotter.suppress_rendering = True
    ui.camera_transition.animations_enabled = False
    app.processEvents()
    measurements = Counter()
    saved = cad.Shape.bounding_box

    def counted(self, *args, **kwargs):
        caller = sys._getframe(1).f_code
        measurements[(Path(caller.co_filename).name, caller.co_name)] += 1
        return saved(self, *args, **kwargs)

    cad.Shape.bounding_box = counted
    try:
        start = perf_counter_ns()
        assert ui.documents.open_file(path=path)
        elapsed = (perf_counter_ns() - start) / 1e6
    finally:
        cad.Shape.bounding_box = saved

    part = ui.action_manager.current_part
    mesh = plotter.actors['main_part'].mapper.dataset
    color = mesh.cell_data.get('FluentCAD_BodyRGB')
    print(f'{path.name}: {elapsed:.1f} ms; {len(part.solids())} solids; {mesh.n_cells:,} triangles')
    for key, count in measurements.most_common(10):
        print(f'{key[0]}:{key[1]}: {count} bounding boxes')
    if color is not None:
        print(f'Color array SHA256: {hashlib.sha256(np.asarray(color).tobytes()).hexdigest()}')
    print(f'Face IDs SHA256: {hashlib.sha256(np.asarray(mesh.cell_data["face_id"]).tobytes()).hexdigest()}')
    window.close()
    plotter.close()
    app.processEvents()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app-root', type=Path, default=ROOT / 'app')
    parser.add_argument('--project', type=Path, default=ROOT / 'example' / 'FluentCAD-Euro-Socket-Demo.fcad')
    args = parser.parse_args()
    sys.path.insert(0, str(args.app_root.resolve()))
    with tempfile.TemporaryDirectory(prefix='fluentcad-open-profile-') as name:
        os.environ['XDG_DATA_HOME'] = os.environ['XDG_CONFIG_HOME'] = name
        measure(args.project.resolve(), Path(name))


if __name__ == '__main__':
    main()

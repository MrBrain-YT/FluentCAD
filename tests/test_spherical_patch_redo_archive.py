"""A native saved Redo stack still needs the format of its newest feature."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_spherical_patch_point import SPHERICAL_PATCH_DATUM_POINT_CLOSEST, SPHERICAL_PATCH_POINT_ARCHIVE
from UI.model.snapshot import load_snapshot, save_snapshot
from test_spherical_patch_point_links import design, patch_projection, point
from test_spherical_sector_point_links import support


def manifest(path):
    with ZipFile(path) as archive:
        return json.loads(archive.read('manifest.json'))


def snapshot_links(graph_data, receiver):
    feature = next(item for item in graph_data['features'] if item['id'] == receiver.id)
    return feature['parameters'].get('links', [])


class SphericalPatchHistoryFormatTest(TestCase):
    def test_graph_history_in_either_direction_counts_towards_archive_version(self):
        graph, target, _, _, _, _, datum, _, receiver, _ = design()
        baseline = graph.to_data()
        link, _ = patch_projection(graph, datum, target)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with_link = graph.to_data()
        original = FeatureGraph.from_data(baseline)
        with TemporaryDirectory() as work:
            for slot in ('undo', 'redo'):
                with self.subTest(slot=slot):
                    path = Path(work) / f'{slot}.fcad'
                    history = {'undo': [], 'redo': []}
                    history[slot] = [with_link]
                    save_snapshot(path, original.latest_solid, [], [], feature_graph=original, graph_history=history)
                    archive = manifest(path)
                    self.assertEqual(archive['version'], SPHERICAL_PATCH_POINT_ARCHIVE)
                    self.assertFalse(snapshot_links(archive['feature_graph'], receiver))
                    self.assertEqual(snapshot_links(archive['graph_history'][slot][0], receiver)[0]['direction_mode'],
                                     SPHERICAL_PATCH_DATUM_POINT_CLOSEST)
                    current, history_read = load_snapshot(path, include_feature_graph=True, include_graph_history=True)[-2:]
                    self.assertEqual(current.to_data(), baseline)
                    self.assertEqual(history_read, history)


class SphericalPatchRedoArchiveTest(TestCase):
    def setUp(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Needs an isolated native desktop for project switching and Redo.')
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if self.app.platformName() != 'xcb':
            self.skipTest('Needs the native X11 Qt/VTK shell.')
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        prefs = QtCore.QSettings(str(self.directory / 'prefs.ini'), QtCore.QSettings.IniFormat)
        self.window = QtWidgets.QMainWindow()
        central = QtWidgets.QWidget()
        with patch('PySide6.QtCore.QSettings', return_value=prefs):
            self.view = LayoutManager(self.window, central)
        self.window.setCentralWidget(central)
        self.window.resize(1030, 695)
        self.window.setLocale(QtCore.QLocale('ru_RU'))
        self.view.shell_language.configure('Russian', True)
        self.window.show()
        self.status = []
        self.view.report_status = self.status.append
        self.addCleanup(self.view.plotter.close)
        self.addCleanup(self.window.close)
        self.addCleanup(self.view.recovery.timer.stop)
        self.app.processEvents()

    def compare_old_loader(self, original, saved):
        baseline = os.environ.get('FLUENTCAD_COMPAT_B65_APP')
        if not baseline:
            return  # The normal test does not need another source checkout.
        code = '''
import pathlib
import sys
from UI.model import snapshot

old_app = pathlib.Path(sys.argv[1]).resolve()
assert pathlib.Path(snapshot.__file__).resolve().is_relative_to(old_app)
original, saved = map(pathlib.Path, sys.argv[2:])
assert snapshot.load_snapshot(original, include_feature_graph=True)[-1] is not None
print('B65 opens the unchanged original.')
try:
    snapshot.load_snapshot(saved, include_feature_graph=True, include_graph_history=True)
except ValueError as exc:
    assert 'unsupported' in str(exc).casefold(), str(exc)
    print(f'B65 rejects the copy with a new recipe only in Redo: {exc}')
else:
    raise AssertionError('The older loader accepted an archive it cannot replay.')
'''
        # Explicit PYTHONPATH and neutral cwd ensure the subprocess imports
        # only the archived older application modules, not this checkout.
        result = subprocess.run(
            [sys.executable, '-c', code, baseline, str(original), str(saved)],
            cwd=self.directory, env={**os.environ, 'PYTHONPATH': baseline},
            text=True, capture_output=True, timeout=60, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        print(result.stdout.strip())

    def test_native_save_after_undo_retains_new_graph_in_redo_and_reopens_exactly(self):
        graph, target, _, _, _, unrelated_sketch, datum, _, receiver, _ = design()
        baseline = FeatureGraph([step for step in graph.features if step.id != unrelated_sketch.id], graph.parameters)
        index = support(baseline, target)[2]
        original, saved = (self.directory / name for name in ('Original.fcad', 'Separate B66 copy.fcad'))
        save_snapshot(original, baseline.latest_solid, [], [], feature_graph=baseline)
        original_digest = hashlib.sha256(original.read_bytes()).hexdigest()
        self.assertLess(manifest(original)['version'], SPHERICAL_PATCH_POINT_ARCHIVE)
        self.assertTrue(self.view.documents.open_file(path=original), self.status)
        manager = self.view.action_manager
        initial = manager.parametric_graph.to_data()
        self.assertFalse(snapshot_links(initial, receiver))
        self.view.edit_project_sketch(receiver)
        self.assertTrue(self.view.start_sketch_surface_projection(), self.status)
        panel = self.view.sketch_modifier_panel
        for combo, item in ((panel.source, datum.id), (panel.target, target.id), (panel.face, index)):
            index_in_combo = combo.findData(item)
            self.assertGreater(index_in_combo, 0)
            combo.setCurrentIndex(index_in_combo)
        self.assertEqual(panel.point.currentData(), DATUM_PICK_ITEM)
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.app.processEvents()
        manager.finish_history_sketch()
        self.app.processEvents()
        self.assertFalse(manager.sketch_editing)
        with_link = manager.parametric_graph.to_data()
        link, = snapshot_links(with_link, receiver)
        self.assertEqual(link['direction_mode'], SPHERICAL_PATCH_DATUM_POINT_CLOSEST)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), initial)
        self.assertEqual(manager.graph_redo, [with_link])
        self.assertFalse(manager.graph_undo)
        self.view.write_document_snapshot(saved)
        self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(), original_digest)
        data = manifest(saved)
        self.assertEqual(data['version'], SPHERICAL_PATCH_POINT_ARCHIVE)
        self.assertFalse(snapshot_links(data['feature_graph'], receiver))
        self.assertFalse(data['graph_history']['undo'])
        self.assertEqual(snapshot_links(data['graph_history']['redo'][0], receiver), [link])
        # A forged downgrade is refused even though the current visible graph
        # has no new links. The reader must inspect Redo too.
        wrong = self.directory / 'Invalid downgrade.fcad'
        with ZipFile(saved) as source, ZipFile(wrong, 'w') as destination:
            for name in source.namelist():
                content = source.read(name)
                if name == 'manifest.json':
                    downgraded = json.loads(content)
                    downgraded['version'] = SPHERICAL_PATCH_POINT_ARCHIVE - 1
                    content = json.dumps(downgraded)
                destination.writestr(name, content)
        with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
            load_snapshot(wrong, include_feature_graph=True, include_graph_history=True)

        self.assertTrue(self.view.documents.open_file(path=saved), self.status)
        self.assertEqual(manager.parametric_graph.to_data(), initial)
        self.assertEqual(len(manager.graph_redo), 1)
        self.assertTrue(manager.redo_solid())
        active = manager.parametric_graph
        self.assertEqual(active.to_data(), with_link)
        restored, = active.results[receiver.id].linked_points
        self.assertLess((restored - point(13., 120., 38.)).length, 2.e-8)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), initial)
        self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(), original_digest)
        self.compare_old_loader(original, saved)

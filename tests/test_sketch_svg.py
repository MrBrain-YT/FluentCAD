"""Insert SVG as editable parametric geometry, not a canvas bitmap."""

import math
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.insert_svg_dialog import InsertSvgDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_svg import import_sketch_svg
from UI.model.snapshot import load_snapshot, save_snapshot


SAMPLE = """<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="50mm" viewBox="0 0 100 50">
   <g transform="translate(5 3)">
      <path d="M 0 0 h 24 v 20 h -24 z"/>
      <circle cx="12" cy="10" r="2"/>
      <ellipse cx="70" cy="12" rx="8" ry="3" transform="skewX(20)"/>
      <path d="M 0 30 Q 6 26 12 30 C 14 35 17 35 18 30"/>
   </g>
</svg>"""


class SketchSvgTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def svg(self, markup):
        path = self.directory / 'Flange.svg'
        path.write_text(markup, encoding='utf-8')
        return path

    def test_exact_conics_beziers_mm_viewbox_scale_and_closed_hole(self):
        params = import_sketch_svg(self.svg(SAMPLE), scale=2, x=3, y=-2, rotation=90)
        self.assertAlmostEqual(params['points']['SVG.P1'][0], 9, places=8)
        self.assertAlmostEqual(params['points']['SVG.P1'][1], 8, places=8)
        circles = [curve for curve in params['entities'] if curve['type'] == 'circle']
        self.assertEqual(len(circles), 1)
        self.assertAlmostEqual(circles[0]['radius'], 4, places=8)
        curves = [curve for curve in params['entities'] if curve['type'] == 'nurbs']
        rational = [curve for curve in curves if curve['weights'] != [1] * (curve['degree'] + 1)]
        self.assertEqual(len(rational), 4)
        self.assertTrue(all(abs(curve['weights'][1] - math.sqrt(.5)) < 1e-10 for curve in rational))
        self.assertEqual([curve['degree'] for curve in curves[-2:]], [2, 3])
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Imported SVG', 'planar_sketch', params, plane.id)
        graph = FeatureGraph([plane, sketch])
        profile_areas = [profile.area for profile in graph.results[sketch.id].profiles]
        self.assertTrue(any(abs(area - (48 * 40 - math.pi * 16)) < .001 for area in profile_areas))
        self.assertTrue(any(abs(area - 4 * math.pi * 8 * 3) < .001 for area in profile_areas))
        # Named points and native circle parameters remain editable and regenerate profiles.
        circles[0]['radius'] = 5
        edited = graph.replacing(Feature(sketch.id, sketch.name, sketch.kind, params, sketch.input_id))
        self.assertTrue(any(abs(face.area - (48 * 40 - math.pi * 25)) < .001
                            for face in edited.results[sketch.id].profiles))

    def test_references_external_xml_and_oversized_content_fail_closed(self):
        for svg in (
            '<!DOCTYPE svg [<!ENTITY x SYSTEM "file:///etc/hosts">]><svg>&x;</svg>',
            '<?xml-stylesheet href="https://example.org/style.css"?><svg/>',
            '<svg><image href="https://example.org/image.png"/></svg>',
            '<svg><use href="file:///not-to-be-read.svg#path"/></svg>',
            '<svg><path d="M0 0 H10" style="fill:url(https://example.org/p)"/></svg>',
            '<svg><script>1</script></svg>',
            '<svg>' + '<g>' * 35 + '<path d="M0 0 H10"/>' + '</g>' * 35 + '</svg>',
            '<svg><!--' + 'x' * (256 * 1024) + '--></svg>',
        ):
            with self.subTest(svg=svg[:65]), self.assertRaises(ValueError):
                import_sketch_svg(self.svg(svg))

    def test_file_command_dialog_places_on_saved_plane_and_undoes_in_one_step(self):
        # Use a fresh Qt application for the native dialog fixture. A long
        # EGL/Qt suite can leave deferred VTK widget destruction pending, and
        # constructing or deleting the next window in that process is unsafe.
        if os.environ.get('FLUENTCAD_SVG_QT_TEST_CHILD') != '1':
            child = subprocess.run(
                [sys.executable, '-X', 'faulthandler', '-m', 'unittest', '-v',
                 'test_sketch_svg.SketchSvgTest.test_file_command_dialog_places_on_saved_plane_and_undoes_in_one_step'],
                cwd=Path(__file__).parent, env={**os.environ, 'FLUENTCAD_SVG_QT_TEST_CHILD': '1'},
                capture_output=True, text=True, timeout=90,
            )
            self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
            return
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        def close_window():
            owner.window.close()
            owner.window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.addCleanup(close_window)
        owner.report_status = Mock()
        manager = owner.action_manager = ActionManager(Mock(actors={}))
        manager.show_parametric_profiles = Mock()
        plane = Feature.create('Machine side', 'datum_plane',
                               {'origin': [40, 50, 60], 'x_dir': [0, 1, 0], 'normal': [1, 0, 0]})
        baseline = FeatureGraph([plane])
        manager.install_parametric_graph(baseline)
        path = self.svg('<svg xmlns="http://www.w3.org/2000/svg"><rect width="25.4mm" height="25.4mm"/></svg>')
        def accept(dialog):
            dialog.plane.setCurrentIndex(3)
            dialog.scale.setValue(2)
            dialog.x.setValue(6)
            dialog.y.setValue(-9)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(path), 'SVG drawing (*.svg)')), \
                patch.object(InsertSvgDialog, 'exec', new=accept), \
                patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            owner.insert_svg()
            warning.assert_not_called()
        graph = manager.parametric_graph
        sketch = graph.features[-1]
        self.assertEqual((sketch.name, sketch.input_id), ('Flange', plane.id))
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline.to_data())
        self.assertTrue(manager.redo_solid())
        manager.show_parametric_profiles.assert_any_call(sketch.id, append=True)
        face, = manager.parametric_graph.results[sketch.id].profiles
        bounds = face.bounding_box()
        self.assertAlmostEqual(face.area, 50.8 ** 2, places=6)
        self.assertAlmostEqual(bounds.min.X, 40)
        self.assertAlmostEqual(bounds.max.X, 40)
        self.assertAlmostEqual(bounds.min.Y, 56)
        self.assertAlmostEqual(bounds.max.Z, 51)
        snapshot = self.directory / 'SVG.fcad'
        save_snapshot(snapshot, None, [], [], feature_graph=graph)
        loaded = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), graph.to_data())
        self.assertEqual(len(loaded.results[sketch.id].profiles), 1)

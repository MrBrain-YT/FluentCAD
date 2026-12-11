"""DXF source units, layer inheritance and import confirmation."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import ezdxf
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.sketch_dxf_import_dialog import SketchDXFImportDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_dxf import dxf_layer_names, import_sketch_dxf


class DXFImportOptionsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_select_geometry_layers_and_use_source_header_or_override_units(self):
        drawing = ezdxf.new(units=ezdxf.units.IN)
        space = drawing.modelspace()
        space.add_circle((0, 0), 2, dxfattribs={'layer': 'Part'})
        space.add_text('Not a sketch entity', dxfattribs={'layer': 'Notes'})
        space.add_lwpolyline([(1, 0), (2, 0), (2, 1)], dxfattribs={'layer': 'Construction'})
        self.assertEqual(dxf_layer_names(drawing), ('Construction', 'Notes', 'Part'))
        data = import_sketch_dxf(drawing, layers=('PART', 'construction'))
        circle = data['entities'][0]
        self.assertAlmostEqual(circle['radius'], 50.8)
        self.assertEqual(len(data['entities']), 3)
        self.assertTrue(all(entity['construction'] for entity in data['entities'][1:]))
        self.assertEqual(import_sketch_dxf(drawing, source_unit='cm', layers=('Part',))['entities'][0]['radius'], 20.)
        with self.assertRaisesRegex(ValueError, 'not supported'):
            import_sketch_dxf(drawing, layers=('Notes',))
        with self.assertRaisesRegex(ValueError, 'no sketch geometry'):
            import_sketch_dxf(drawing, layers=())

    def test_transformed_block_layer_zero_inherits_the_insert_layer(self):
        drawing = ezdxf.new(units=ezdxf.units.MM)
        sketch = drawing.blocks.new('Sketch')
        sketch.add_line((0, 0), (2, 0))
        sketch.add_circle((0, 4), 1, dxfattribs={'layer': 'Holes'})
        drawing.modelspace().add_blockref('Sketch', (11, 3), dxfattribs={'layer': 'Construction'})
        self.assertEqual(dxf_layer_names(drawing), ('Construction', 'Holes'))
        line = import_sketch_dxf(drawing, layers=('construction',))
        self.assertEqual(list(line['points'].values()), [[11., 3.], [13., 3.]])
        self.assertTrue(line['entities'][0]['construction'])
        circle = import_sketch_dxf(drawing, layers=('holes',))
        self.assertEqual(list(circle['points'].values()), [[11., 7.]])
        self.assertFalse(circle['entities'][0]['construction'])

    def test_actual_dialog_selects_named_plane_units_and_exact_layer(self):
        drawing = ezdxf.new(units=0)
        drawing.modelspace().add_circle((2, 0), 1, dxfattribs={'layer': 'Keep'})
        drawing.modelspace().add_circle((0, 0), 5, dxfattribs={'layer': 'Skip'})
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.action_manager = manager = ActionManager(Mock(actors={}))
        owner.panel_inputs = Mock()
        owner.report_status = Mock()
        manager.document_units = 'in'
        plane = Feature.create('Raised', 'datum_plane', {'origin': [0, 0, 40]})
        data = FeatureGraph([plane], {'stock': 3}).to_data()
        data['parameter_annotations'] = {'stock': {'comment': 'Keep this', 'favorite': True}}
        graph = FeatureGraph.from_data(data)
        manager.parametric_graph = graph
        manager.install_parametric_graph = Mock()
        manager.show_parametric_profiles = Mock()

        def choose(dialog):
            self.assertIsInstance(dialog, SketchDXFImportDialog)
            self.assertEqual(dialog.units.currentData(), 'in')
            dialog.units.setCurrentIndex(dialog.units.findData('cm'))
            dialog.plane.setCurrentIndex(dialog.plane.findData(plane.id))
            dialog.layers.findItems('Skip', QtCore.Qt.MatchExactly)[0].setCheckState(QtCore.Qt.CheckState.Unchecked)
            self.assertEqual(dialog.selected_layers(), ('Keep',))
            return QtWidgets.QDialog.Accepted

        with TemporaryDirectory() as directory:
            path = Path(directory) / 'Source.dxf'
            drawing.saveas(path)
            with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(path), 'DXF')), \
                    patch.object(QtWidgets.QMessageBox, 'warning') as warning:
                owner.panel_inputs.exec_dialog.side_effect = choose
                owner.import_dxf()
                warning.assert_not_called()
                imported = manager.install_parametric_graph.call_args.args[0]
                self.assertEqual(imported.features[-1].input_id, plane.id)
                self.assertEqual(imported.to_data()['parameter_annotations'], data['parameter_annotations'])
                self.assertTrue(manager.install_parametric_graph.call_args.kwargs['preserve_camera'])
                result = imported.results[imported.features[-1].id]
                self.assertEqual(len(result.profiles), 1)
                self.assertAlmostEqual(result.profiles[0].center().X, 20.)
                self.assertAlmostEqual(result.profiles[0].center().Z, 40.)
                manager.install_parametric_graph.reset_mock()
                owner.panel_inputs.exec_dialog.side_effect = None
                owner.panel_inputs.exec_dialog.return_value = QtWidgets.QDialog.Rejected
                owner.import_dxf()
                manager.install_parametric_graph.assert_not_called()
                self.assertIs(manager.parametric_graph, graph)

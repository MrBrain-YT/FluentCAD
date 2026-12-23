"""Typed 3D coordinates keep unit meaning, input text, and atomic sketch edits."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.inline_spatial_sketch import InlineSpatialSketch
from UI.main.spatial_coordinate_field import SpatialCoordinateField
from UI.model.expressions import Quantity
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


class SpatialCoordinateFieldTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_numeric_arithmetic_scales_once_and_explicit_units_keep_their_meaning(self):
        field=SpatialCoordinateField('X')
        self.addCleanup(field.deleteLater)
        field.change_unit('in')
        self.assertEqual(field.text(),'0')
        variables={'stock':Quantity(17.5,(1,0),False)}
        samples=(
            ('1.5',38.1),('1 / 4',6.35),('-0.5',-12.7),
            ('3,5 мм + 1 in',28.9),('2 cm - .1 in',17.46),
            ('stock / 2 + 5 мм',13.75),('0',0.),
        )
        for text,expected in samples:
            with self.subTest(text=text):
                field.setText(text)
                self.assertAlmostEqual(field.resolve(variables),expected)
        for text in ('','unknown','1 / 0','1 m * 1 m','30 deg','1e9 mm'):
            with self.subTest(text=text),self.assertRaises(ValueError):
                field.setText(text)
                field.resolve(variables)
        self.assertEqual(field.text(),'1e9 mm')
        text='1'+' + 0'*100
        field.setText(text)
        self.assertEqual(field.text(),text)
        with self.assertRaisesRegex(ValueError,'256 characters'):
            field.resolve({})

    def test_unit_switch_preserves_loaded_precision_expression_and_invalid_text(self):
        field=SpatialCoordinateField('Y')
        self.addCleanup(field.deleteLater)
        field.setLocale(QtCore.QLocale('ru_RU'))
        original=13.123456789012345
        field.setValue(original)
        self.assertEqual(field.resolve({}),original)
        field.change_unit('in')
        self.assertEqual(field.resolve({}),original)
        field.change_unit('mm')
        self.assertEqual(field.resolve({}),original)
        field.setText('12,5 / 2')
        field.change_unit('cm')
        self.assertAlmostEqual(field.resolve({}),6.25)
        self.assertEqual(field.text(),'0,625')
        field.setText('2,5 мм + span')
        field.change_unit('ft')
        self.assertEqual(field.text(),'2,5 мм + span')
        self.assertAlmostEqual(field.resolve({'span':5.}),7.5)
        field.setText('4 /')
        field.change_unit('mm')
        self.assertEqual(field.text(),'4 /')
        with self.assertRaises(ValueError):
            field.resolve({})


class InlineSpatialCoordinateSessionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        plane=Feature.create('Tilted offset axes','datum_plane',{
            'origin':[12.,-8.,3.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.],
        })
        sketch=Feature.create('Spatial coordinates','planar_sketch',{'entities':[]},plane.id)
        self.original=FeatureGraph([plane,sketch],{'span':'2 in','angle':'30 deg'})
        self.plane,self.sketch=plane,sketch
        self.manager=Mock(history_edit_graph=self.original,history_edit_id=sketch.id,
                          sketch_editing=True,document_units='in')
        self.manager.get_current_sketch_data.return_value={'sketch_func':[]}
        self.owner=SimpleNamespace(action_manager=self.manager,plotter=Mock())
        self.editor=InlineSpatialSketch(self.owner)
        self.editor._show_anchor=Mock()
        self.editor._update_preview=Mock()
        self.addCleanup(self.editor.deleteLater)
        self.editor.checkbox.setChecked(True)

    def fields(self,x,y,z):
        for field,text in zip(self.editor.coordinates,(x,y,z),strict=True):
            field.setText(text)

    def test_invalid_axis_does_not_apply_partial_point_or_take_focus_from_field(self):
        self.editor.start('line')
        self.fields('0','0','0')
        self.assertTrue(self.editor.add_typed_point())
        self.assertEqual(self.editor.points,[[0.,0.,0.]])
        before=self.manager.history_edit_graph.to_data()
        self.owner.plotter.setFocus.reset_mock()
        self.fields('span','angle','1')
        self.assertFalse(self.editor.add_typed_point())
        self.assertEqual(self.editor.points,[[0.,0.,0.]])
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        reason=self.manager.status_callback.call_args.args[0]
        self.assertIn('coordinate Y',reason)
        self.assertIn('length units',reason)
        self.assertEqual(self.editor.coordinates[1].selectedText(),'angle')
        self.owner.plotter.setFocus.assert_not_called()
        self.editor.coordinates[1].setText('1,5 мм')
        self.assertTrue(self.editor.add_typed_point())
        self.assertEqual(self.editor.points,[[0.,0.,0.],[50.8,1.5,25.4]])
        self.owner.plotter.setFocus.assert_called_once()

    def test_reset_discards_old_input_when_leaving_the_sketch(self):
        self.editor.start('line')
        self.fields('span','unfinished /','-3')
        self.editor.reset()
        self.assertFalse(self.editor.enabled)
        self.assertFalse(self.editor.active)
        self.assertEqual([field.text() for field in self.editor.coordinates],['0','0','0'])

    def test_precise_edit_and_archive_store_model_mm_not_display_expression(self):
        self.editor.start('line')
        self.fields('0','0','0')
        QtTest.QTest.keyClick(self.editor.coordinates[2],QtCore.Qt.Key_Return)
        self.assertEqual(len(self.editor.points),1)
        self.fields('span/2','1 in + 2 mm','-1 / 2')
        QtTest.QTest.keyClick(self.editor.coordinates[2],QtCore.Qt.Key_Return)
        self.assertEqual(self.editor.points[-1],[25.4,27.4,-12.7])
        self.assertTrue(self.editor.finish())
        before=self.manager.history_edit_graph.to_data()
        self.editor.point_index.setCurrentIndex(1)
        self.manager.document_units='cm'
        self.editor.refresh_coordinate_units()
        self.assertAlmostEqual(self.editor.coordinates[0].resolve({}),25.4)
        self.assertIn('cm',self.editor.coordinate_units.text())
        self.fields('2.54','1 / 0','-1.27')
        self.assertFalse(self.editor.edit_selected_point())
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        self.assertEqual(self.editor.coordinates[1].text(),'1 / 0')
        self.editor.coordinates[1].setText('30 mm')
        QtTest.QTest.keyClick(self.editor.coordinates[1],QtCore.Qt.Key_Return)
        graph=self.manager.history_edit_graph
        row,=graph.feature_step(self.sketch.id).parameters['inline_spatial_curves']
        np.testing.assert_allclose(row['points'][1],[25.4,30.,-12.7],atol=1.e-10)
        support=graph.results[self.plane.id]
        edge=graph.results[self.sketch.id].inline_spatial_edges[0][1]
        np.testing.assert_allclose(tuple(edge.position_at(1)),tuple(support.from_local_coords(tuple(row['points'][1]))),atol=1.e-8)
        with TemporaryDirectory() as loc:
            file=Path(loc,'Spatial coordinates.fcad')
            save_snapshot(file,None,[],[],feature_graph=graph,units='cm')
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
        loaded.set_parameters({'span':'3 in','angle':'30 deg'})
        persisted=loaded.feature_step(self.sketch.id).parameters['inline_spatial_curves'][0]['points']
        self.assertEqual(persisted,row['points'])
        self.assertNotEqual(graph.to_data(),self.original.to_data())
        self.assertFalse(self.original.feature_step(self.sketch.id).parameters.get('inline_spatial_curves'))

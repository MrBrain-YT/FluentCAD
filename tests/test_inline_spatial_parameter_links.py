"""Named 3D coordinate expressions replay through consuming solid features."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.inline_spatial_geometry import SPATIAL_COORDINATE_LINK_ARCHIVE, SPATIAL_COORDINATE_LINKS
from UI.model.sketch_sweep import sweep_curves
from UI.model.snapshot import load_snapshot,save_snapshot
import test_inline_spatial_coordinates as coordinate_fixture


def linked_sweep():
    support=Feature.create('Support','datum_plane',{})
    profile=Feature.create('Tooling section','planar_sketch',{
        'points':{'c':[0.,0.]},'entities':[{'type':'circle','center':'c','radius':1.2}],
    },support.id)
    path=Feature.create('Adjustable route','planar_sketch',{
        'entities':[],
        'inline_spatial_curves':[{
            'id':'route','kind':'line','points':[[0.,0.,0.],[0.,0.,'travel / 2 + 0.1 in']],
            SPATIAL_COORDINATE_LINKS:True,
        }],
    },support.id)
    prefix=FeatureGraph([support,profile,path],{'travel':'20 mm','tilt':'33 deg'})
    reference,=tuple(key for key,_ in sweep_curves(prefix.results) if key[0]==path.id)
    sweep=Feature.create('Actual profile follows the 3D edge','sweep',{
        'profile_key':prefix.results[profile.id].profile_keys[0],'path':[list(reference)],
    },profile.id)
    return prefix.inserting(3,[sweep]),path,profile,sweep,reference


class InlineSpatialParameterGraphTest(unittest.TestCase):
    def assert_sweep(self,graph,path,sweep,reference,end):
        result=graph.results[path.id]
        self.assertFalse(result.profiles)
        self.assertEqual(len(result.inline_spatial_edges),1)
        self.assertEqual((path.id,result.inline_spatial_edges[0][0]),reference)
        self.assertAlmostEqual(result.inline_spatial_edges[0][1].length,end,places=7)
        self.assertAlmostEqual(graph.results[sweep.id].volume, math.pi*1.2**2*end,places=7)

    def test_exact_native_path_rebuilds_consumer_and_stays_linked_after_reopen(self):
        graph,path,profile,sweep,reference=linked_sweep()
        self.assertSetEqual(feature_dependencies(sweep),{path.id,profile.id})
        self.assert_sweep(graph,path,sweep,reference,12.54)
        before=graph.feature_step(path.id).parameters
        graph.set_parameters({'travel':'30 mm','tilt':'33 deg'})
        self.assert_sweep(graph,path,sweep,reference,17.54)
        self.assertEqual(graph.feature_step(path.id).parameters,before)
        with TemporaryDirectory() as loc:
            file=Path(loc,'Parametric XYZ.fcad')
            save_snapshot(file,graph.latest_solid,[],[],feature_graph=graph,units='in')
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(path.id).parameters,before)
            loaded.set_parameters({'travel':'2 in','tilt':'33 deg'})
            self.assert_sweep(loaded,path,sweep,reference,27.94)
            with ZipFile(file) as original:
                files={name:original.read(name) for name in original.namelist()}
            meta=json.loads(files['manifest.json'])
            self.assertEqual(meta['version'],SPATIAL_COORDINATE_LINK_ARCHIVE)
            meta['version']-=1
            files['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as archive:
                for name,data in files.items():
                    archive.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'linked 3D coordinates archive'):
                load_snapshot(file)

    def test_dangling_non_length_collapsed_or_unflagged_coordinates_never_commit(self):
        graph,path,_,sweep,reference=linked_sweep()
        before=graph.to_data()
        for value,reason in (
            ('-5.08 mm','must be distinct'),('20 deg','incompatible units'),('2e7 mm','Invalid embedded'),
        ):
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,reason):
                graph.set_parameters({'travel':value,'tilt':'33 deg'})
            self.assertEqual(graph.to_data(),before)
        with self.assertRaisesRegex(ValueError,'numeric user parameter'):
            graph.set_parameters({'tilt':'33 deg'})
        params=graph.feature_step(path.id).parameters
        del params['inline_spatial_curves'][0][SPATIAL_COORDINATE_LINKS]
        with self.assertRaisesRegex(ValueError,'explicit linked curve recipe'):
            graph.edit(path.id,parameters=params)
        self.assertEqual(graph.to_data(),before)
        self.assert_sweep(graph,path,sweep,reference,12.54)

    def test_archives_keep_version_when_only_redo_contains_live_coordinates(self):
        linked,path,_,sweep,reference=linked_sweep()
        fixed=FeatureGraph.from_data(linked.to_data())
        args=fixed.feature_step(path.id).parameters
        row,=args['inline_spatial_curves']
        row['points'][1][2]=12.54
        row.pop(SPATIAL_COORDINATE_LINKS)
        fixed.edit(path.id,parameters=args)
        with TemporaryDirectory() as loc:
            file=Path(loc,'XYZUndoRedo.fcad')
            save_snapshot(file,fixed.latest_solid,[],[],feature_graph=fixed,
                          graph_history={'undo':[],'redo':[linked.to_data()]})
            with ZipFile(file) as archive:
                manifest=json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'],SPATIAL_COORDINATE_LINK_ARCHIVE)
            _,_,_,current,history=load_snapshot(file,include_feature_graph=True,include_graph_history=True)
        recovered=FeatureGraph.from_data(history['redo'][0])
        recovered.set_parameters({'travel':'30 mm','tilt':'33 deg'})
        self.assert_sweep(current,path,sweep,reference,12.54)
        self.assert_sweep(recovered,path,sweep,reference,17.54)

    def test_active_recipe_rejects_flag_without_links_and_literal_string_without_parameter(self):
        graph,path,_,_,_=linked_sweep()
        for expression,reason in (('2 in','numeric user parameter'),(2.,'explicit linked curve recipe')):
            saved=graph.feature_step(path.id).parameters
            saved['inline_spatial_curves'][0]['points'][1][2]=expression
            with self.assertRaisesRegex(ValueError,reason):
                graph.edit(path.id,parameters=saved)


class InlineSpatialParameterInteractionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        coordinate_fixture.InlineSpatialCoordinateSessionTest.setUp(self)

    def fields(self,*coords):
        coordinate_fixture.InlineSpatialCoordinateSessionTest.fields(self,*coords)

    def test_multiple_formula_axes_stay_linked_through_numeric_edit_then_explicit_freeze(self):
        self.editor.start('line')
        self.assertFalse(self.editor.live_coordinates.isChecked())
        self.fields('0','0','0')
        self.assertTrue(self.editor.add_typed_point())
        self.editor.live_coordinates.setChecked(True)
        self.fields('span / 2','0,3 мм + span/4','1 / 4')
        self.assertTrue(self.editor.add_typed_point())
        np.testing.assert_allclose(self.editor.points[1],[25.4,13.,6.35],atol=1.e-9)
        self.editor.finish()
        staged=self.manager.history_edit_graph
        row,=staged.feature_step(self.sketch.id).parameters['inline_spatial_curves']
        self.assertIs(row[SPATIAL_COORDINATE_LINKS],True)
        self.assertEqual(row['points'][1],['span / 2','0.3 mm + span/4',6.35])
        self.editor.point_index.setCurrentIndex(1)
        self.assertTrue(self.editor.live_coordinates.isChecked())
        self.assertEqual(self.editor.coordinates[0].text(),'span / 2')
        self.editor.coordinates[2].setText('1.2 cm')
        QtTest.QTest.keyClick(self.editor.coordinates[2],QtCore.Qt.Key_Return)
        staged=self.manager.history_edit_graph
        row,=staged.feature_step(self.sketch.id).parameters['inline_spatial_curves']
        self.assertEqual(row['points'][1],['span / 2','0.3 mm + span/4',12.])
        prev=staged.to_data()
        self.editor.coordinates[1].setText('angle')
        self.assertFalse(self.editor.edit_selected_point())
        self.assertEqual(self.manager.history_edit_graph.to_data(),prev)
        self.editor.coordinates[1].setText('0.3 mm + span/4')
        self.editor.live_coordinates.setChecked(False)
        self.assertTrue(self.editor.edit_selected_point())
        frozen=self.manager.history_edit_graph
        row,=frozen.feature_step(self.sketch.id).parameters['inline_spatial_curves']
        self.assertNotIn(SPATIAL_COORDINATE_LINKS,row)
        np.testing.assert_allclose(row['points'][1],[25.4,13.,12.],atol=1.e-9)
        frozen.set_parameters({'span':'3 in','angle':'30 deg'})
        self.assertEqual(frozen.feature_step(self.sketch.id).parameters['inline_spatial_curves'][0],row)
        self.assertFalse(self.original.feature_step(self.sketch.id).parameters.get('inline_spatial_curves'))

    def test_fit_spline_buffers_linked_points_without_committing_until_finished(self):
        self.editor.start('fit_spline')
        baseline=self.manager.history_edit_graph.to_data()
        self.editor.live_coordinates.setChecked(True)
        for xyz in (('0','0','0'),('span/4','2 mm','3 mm'),('span/2','0','5 mm')):
            self.fields(*xyz)
            self.assertTrue(self.editor.add_typed_point())
            self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        self.assertTrue(self.editor.finish())
        staged=self.manager.history_edit_graph
        row,=staged.feature_step(self.sketch.id).parameters['inline_spatial_curves']
        self.assertTrue(row[SPATIAL_COORDINATE_LINKS])
        self.assertEqual(row['points'][1][0],'span/4')
        staged.set_parameters({'span':'3 in','angle':'30 deg'})
        actual=staged.results[self.sketch.id].inline_spatial_edges[0][1].position_at(1.)
        support=staged.results[self.plane.id]
        np.testing.assert_allclose(tuple(actual),tuple(support.from_local_coords((38.1,0.,5.))),atol=1.e-8)

"""Finite sewn and curved cutters keep exact material interface lineage."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep, _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_body_mixed import MIXED_BODY_SPLIT
from UI.model.split_body_native_partition import (
    NATIVE_SPLIT_REVIEW, NATIVE_SPLIT_REVIEW_VERSION, _sign_column, native_piece_volume, pack_native_partition,
    prepare_native_batch, prepare_native_partition,
)
from UI.model.surface_body import OPEN_SHELL_STITCH_KIND, PATCH_KIND, SewnSurfaceBody, SurfaceBody


def solid(x=0.):
    return cad.Solid.make_box(20.,20.,20.,cad.Plane(origin=(x-10.,-10.,-10.)))


def plane(normal, offset=0.):
    return {'tool': {'kind':'plane','origin':[0.,0.,0.],'normal':list(normal)}, 'extend':True,'offset':offset}


def sheet(feature_id, offset=0., extend=False):
    return {'tool':{'kind':'surface','feature_id':feature_id}, 'extend':extend,'offset':offset}


def roof_graph(*extra_stock):
    base = _frozen(solid(),*extra_stock)
    items = [base]
    panels = []
    for side, slope in ((-1,.2),(1,-.1)):
        origin = Feature.create('Roof datum', 'datum_plane', {'origin':[0.,0.,'roofheight'],
                                 'x_dir':[1.,0.,slope], 'normal':[-slope,0.,1.]})
        half = 15.*math.hypot(1.,slope)
        lo,hi = (-half,0.) if side < 0 else (0.,half)
        sketch = Feature.create('Roof profile', 'planar_sketch', {'points':{'a':[lo,-30.], 'b':[hi,-30.],
                  'c':[hi,30.], 'd':[lo,30.]}, 'entities':[{'type':'line','points':['a','b','c','d','a']}]},origin.id)
        items.extend((origin,sketch))
        prefix = FeatureGraph(items, {'roofheight':'0 mm'})
        panel = Feature.create('Roof side',PATCH_KIND,{'profile_key':prefix.results[sketch.id].profile_keys[0]},sketch.id)
        items.append(panel)
        panels.append(panel)
    joined = Feature.create('Joined pitched sheet',OPEN_SHELL_STITCH_KIND,{'second_surface_id':panels[1].id},panels[0].id)
    items.append(joined)
    return FeatureGraph(items, {'roofheight':'0 mm'}),base,joined


def solve(value, _dimension):
    return float(value)


class NativeSplitGeometryTest(unittest.TestCase):
    def test_sewn_sheet_and_plane_use_exact_provenance_after_stock_edit(self):
        graph,base,roof = roof_graph(cad.Solid.make_sphere(2.).translate((40.,0.,0.)))
        stock = graph.latest_solid
        names = graph.body_names[base.id]
        cutters = [sheet(roof.id), plane((0.,1.,0.))]
        self.assertIsInstance(graph.results[roof.id], SewnSurfaceBody)
        source_bytes = _brep(stock)
        result = prepare_native_partition(stock, base.id, names, 0, cutters, graph.results, solve)
        self.assertEqual(result.signatures, ('nn','np','pn','pp'))
        self.assertAlmostEqual(sum(body.volume for key,body in result.cells if key.startswith('n')),3700.,places=6)
        step = Feature.create('Native stitched split','split_body',pack_native_partition(result,cutters,names,['np']),base.id)
        self.assertEqual(feature_dependencies(step),{base.id,roof.id})
        updated = graph.inserting(len(graph.features),[step])
        retained = updated.body_names[step.id]
        self.assertTrue(updated.latest_solid.solids()[-1].is_same(stock.solids()[-1]))
        self.assertAlmostEqual(updated.latest_solid.solids()[0].volume,1850.,places=6)
        self.assertEqual(_brep(stock),source_bytes)
        updated.set_parameters({'roofheight':'1 mm'})
        self.assertEqual(updated.body_names[step.id],retained)
        self.assertAlmostEqual(updated.latest_solid.solids()[0].volume,2050.,places=6)
        with TemporaryDirectory() as work:
            path = Path(work)/'Finite sheets.fcad'
            save_snapshot(path,updated.latest_solid,[],[],feature_graph=updated)
            with zipfile.ZipFile(path) as archive:
                files = {name:archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'],NATIVE_SPLIT_REVIEW_VERSION)
            restored = load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(restored.body_names[step.id],retained)
            self.assertIn(step.id,restored.with_suppression([roof.id],True).blocked)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            with zipfile.ZipFile(path,'w') as archive:
                for name,value in files.items():
                    archive.writestr(name,value)
            with self.assertRaisesRegex(ValueError,'finite native Split Body archive'):
                load_snapshot(path,include_feature_graph=True)

    def test_single_bspline_sheet_separates_by_actual_interface_not_centroid(self):
        stock = cad.Part([solid()])
        points = [[cad.Vector(x,y,.012*x*x+.016*y*y) for y in (-14.,-5.,5.,14.)]
                  for x in (-14.,-5.,5.,14.)]
        face = cad.Face.make_surface_from_array_of_points(points)
        self.assertEqual(face.geom_type,cad.GeomType.BSPLINE)
        result = prepare_native_partition(stock,'base',('stock',),0,[sheet('curve')],
                                          {'curve':SurfaceBody(face)},solve)
        self.assertEqual(result.signatures,('n','p'))
        self.assertAlmostEqual(sum(native_piece_volume(c) for _,c in result.cells),8000.,places=6)
        self.assertTrue(all(any(f.geom_type == cad.GeomType.BSPLINE for f in c.faces()) for _,c in result.cells))

    def test_partial_and_coincident_sheet_reject_without_writing(self):
        stock = cad.Part([solid()])
        base = _brep(stock)
        tiny = cad.Face.make_rect(2.,2.)
        with self.assertRaisesRegex(ValueError,'internal material interface'):
            prepare_native_partition(stock,'base',('stock',),0,[plane((1.,0.,0.)),sheet('tiny')],
                                     {'tiny':SurfaceBody(tiny)},solve)
        with self.assertRaisesRegex(ValueError,'coincide|unique native|same native'):
            prepare_native_partition(stock,'base',('stock',),0,[plane((0.,0.,1.)),sheet('full')],
                                     {'full':SurfaceBody(cad.Face.make_rect(35.,35.))},solve)
        self.assertEqual(_brep(stock),base)

    def test_consistent_signs_propagate_except_across_reviewed_cut(self):
        edges = [(0,1,0,'n','p'),(0,2,1,'p','n'),(1,3,1,'p','n')]
        self.assertEqual(_sign_column(4,edges,0),['n','p','n','p'])
        with self.assertRaisesRegex(ValueError,'reconnect'):
            _sign_column(4,edges+[(2,3,1,'p','n')],0)
        with self.assertRaisesRegex(ValueError,'disconnected'):
            _sign_column(5,edges,0)

    def test_batch_keeps_one_piece_per_named_body_and_untouched_neighbor(self):
        stock = cad.Part([solid(-26.),solid(26.),cad.Solid.make_sphere(1.).translate((80.,0.,0.))])
        names = ('left','right','outside')
        rows = [plane((0.,0.,1.)),plane((0.,1.,0.))]
        result = prepare_native_batch(stock,'root',names,[1,0],rows,{},solve)
        with self.assertRaisesRegex(ValueError,'each reviewed target'):
            result.commit([(0,'np')])
        shape,keys = result.commit([(0,'np'),(1,'pp')])
        self.assertEqual(keys,((0,'np'),(1,'pp')))
        self.assertTrue(shape.solids()[-1].is_same(stock.solids()[-1]))
        self.assertEqual(result.body_names(names,'partition',keys)[-1],'outside')
        params = pack_native_partition(result,rows,names,keys)
        self.assertTrue(params[MIXED_BODY_SPLIT][NATIVE_SPLIT_REVIEW])


class NativeSplitViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def close_owned(self, dialog):
        if dialog is not None and isValid(dialog) and self.owner.active_operation_dialog is dialog:
            dialog.reject()
        dispose_viewport_test_widget(dialog)

    def test_stitched_catalog_tool_one_native_partition_and_undo(self):
        graph,_,roof = roof_graph()
        owner,manager = self.owner,self.owner.action_manager
        manager.install_parametric_graph(graph,reset_history=True)
        body = manager.current_part
        dialog = owner.open_split_body_mixed()
        self.addCleanup(self.close_owned,dialog)
        index = dialog.catalog.findData({'kind':'surface','feature_id':roof.id})
        self.assertGreater(index,0)
        self.assertFalse(dialog.catalog.model().item(index).isEnabled())
        dialog.finite_mode.setChecked(True)
        self.assertTrue(dialog.catalog.model().item(index).isEnabled())
        dialog.catalog.setCurrentIndex(index)
        self.assertFalse(dialog.extend.isEnabled())
        self.assertTrue(dialog.save_tool(False))
        self.assertEqual(dialog.piece_list.count(),2,dialog.note.text())
        dialog.piece_list.item(1).setCheckState(QtCore.Qt.Unchecked)
        self.assertTrue(dialog.ok.isEnabled(),dialog.note.text())
        self.assertIs(manager.current_part,body)
        self.assertTrue(all(not actor.GetPickable() for actor in dialog.preview_actors))
        dialog.ok.click()
        step = manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[MIXED_BODY_SPLIT][NATIVE_SPLIT_REVIEW])
        editor = owner.edit_feature_settings(step)
        self.addCleanup(self.close_owned,editor)
        self.assertTrue(editor.finite_mode.isChecked())
        self.assertEqual(editor.selection(),('n',))
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())

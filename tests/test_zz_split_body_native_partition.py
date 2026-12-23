"""Finite sewn and curved cutters keep exact material interface lineage."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep, _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.hinged_split_tool import (
    HINGED_SHEET_ROW, HINGED_SINGLE_ARCHIVE, HINGED_SINGLE_TOOL, HINGED_SPLIT_ARCHIVE,
    can_extend_hinged_sheet, extend_hinged_sheet,
)
from UI.main.split_body_dialog import SplitBodyDialog
from UI.model.body_visibility import solid_body_reference
from UI.model.split_body_surface import split_body_with_surface
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_body_mixed import (
    MIXED_BODY_SPLIT, NATIVE_GENERATED_EXTENT_ROW, NATIVE_SPLINE_RANGE_ROW, pinned_split_face, prepare_mixed_partition,
)
from UI.model.split_body_native_partition import (
    NATIVE_BATCH_GENERATED_EXTENT_VERSION, NATIVE_BATCH_SPLINE_RANGE_VERSION, NATIVE_SPLIT_REVIEW, NATIVE_SPLIT_REVIEW_VERSION, _sign_column, native_piece_volume, pack_native_partition,
    prepare_native_batch, prepare_native_partition,
)
from UI.model.surface_body import OPEN_SHELL_STITCH_KIND, PATCH_KIND, SewnSurfaceBody, SurfaceBody


def solid(x=0.):
    return cad.Solid.make_box(20.,20.,20.,cad.Plane(origin=(x-10.,-10.,-10.)))


def plane(normal, offset=0.):
    return {'tool': {'kind':'plane','origin':[0.,0.,0.],'normal':list(normal)}, 'extend':True,'offset':offset}


def sheet(feature_id, offset=0., extend=False):
    return {'tool':{'kind':'surface','feature_id':feature_id}, 'extend':extend,'offset':offset}


def roof_graph(*extra_stock, width=15., depth=30.):
    base = _frozen(solid(),*extra_stock)
    items = [base]
    panels = []
    for side, slope in ((-1,.2),(1,-.1)):
        origin = Feature.create('Roof datum', 'datum_plane', {'origin':[0.,0.,'roofheight'],
                                 'x_dir':[1.,0.,slope], 'normal':[-slope,0.,1.]})
        half = width * math.hypot(1., slope)
        lo,hi = (-half,0.) if side < 0 else (0.,half)
        sketch = Feature.create('Roof profile', 'planar_sketch', {'points':{'a':[lo,-depth], 'b':[hi,-depth],
                  'c':[hi,depth], 'd':[lo,depth]}, 'entities':[{'type':'line','points':['a','b','c','d','a']}]},origin.id)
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


def native_spline_with_plane():
    from test_spline_range_split_body import holed_split_graph

    graph, base, cutter, target, _ = holed_split_graph()
    datum = Feature.create('Divider at 2.85', 'datum_plane', {'origin': [2.85, 0., 0.],
                           'normal': [1., 0., 0.], 'x_dir': [0., 1., 0.]})
    graph = graph.inserting(len(graph.features), [datum])
    rows = [{**sheet(cutter.id, extend=True), NATIVE_SPLINE_RANGE_ROW: 2},
            {'tool': {'kind': 'plane', 'feature_id': datum.id}, 'extend': True, 'offset': 0.}]
    return graph, base, cutter, target, rows


def native_generated_with_plane():
    from test_generated_split_body import graph_fixture

    original, base, face, _ = graph_fixture()
    datum = Feature.create('Divider at Z2', 'datum_plane', {'origin': [0., 0., 2.]})
    graph = original.inserting(len(original.features), [datum])
    reference = pinned_split_face(graph.latest_solid, base.id, graph.body_names[base.id], face)
    rows = [{'tool': reference, 'extend': True, 'offset': 0., NATIVE_GENERATED_EXTENT_ROW: 'extrusion'},
            {'tool': {'kind': 'plane', 'feature_id': datum.id}, 'extend': True, 'offset': 0.}]
    return graph, base, face, rows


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

    def test_extended_spline_and_plane_keep_native_openings_and_reviewed_piece_keys(self):
        graph, base, cutter, target, rows = native_spline_with_plane()
        stock, names = graph.latest_solid, graph.body_names[base.id]
        bytes_before = _brep(stock)
        result = prepare_native_partition(stock, base.id, names, target, rows, graph.results, solve)
        self.assertEqual(result.signatures, ('nn', 'np', 'pn', 'pp'))
        self.assertEqual(len(result.tools[0].cutter.inner_wires()), 2)
        original = stock.solids()[target]
        self.assertAlmostEqual(sum(native_piece_volume(b) for _, b in result.cells), native_piece_volume(original), places=6)
        for key, body in result.cells:
            faces = [f for f in body.faces() if f.geom_type == cad.GeomType.BEZIER]
            self.assertEqual(len(faces), 1, key)
            self.assertEqual(len(faces[0].inner_wires()), 1)
        packed = pack_native_partition(result, rows, names, ['np', 'pn'])
        step = Feature.create('Extended cut with native reviews', 'split_body', packed, base.id)
        built = graph.inserting(len(graph.features), [step])
        solid_names = built.body_names[step.id]
        self.assertEqual(len(built.latest_solid.solids()), 3)
        self.assertEqual(_brep(stock), bytes_before)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'spline-pieces.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(file) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], NATIVE_BATCH_SPLINE_RANGE_VERSION)
            restored = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(restored.feature_step(step.id), step)
            self.assertEqual(restored.body_names[step.id], solid_names)
            self.assertIn(step.id, restored.with_suppression([cutter.id], True).blocked)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            with zipfile.ZipFile(file, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'archive'):
                load_snapshot(file, include_feature_graph=True)

    def test_extended_native_spline_rejects_changed_openings_mixed_recipe_and_offset(self):
        graph, base, _, target, rows = native_spline_with_plane()
        stock, names = graph.latest_solid, graph.body_names[base.id]
        for first, message in (
            ({**rows[0], NATIVE_SPLINE_RANGE_ROW: 1}, 'changed its reviewed openings'),
            ({**rows[0], 'offset': 1.}, 'zero-offset'),
            ({**rows[0], 'extend': False}, 'zero-offset'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                prepare_native_partition(stock, base.id, names, target, [first, rows[1]], graph.results, solve)
        with self.assertRaisesRegex(ValueError, 'extension and offset settings'):
            prepare_mixed_partition(stock, base.id, names, target, rows, graph.results, solve)

    def test_extended_extrusion_and_revolution_partition_native_material_sides(self):
        from test_generated_split_body import native_tool, stock as extrusion_stock
        from test_generated_revolved_split import cutter, stock as revolution_stock, swept_volume

        for tool, target, station, expected_inside in (
                (native_tool(), extrusion_stock(), 2., None),
                (cutter(), revolution_stock(), 3., swept_volume())):
            with self.subTest(kind=tool.geom_type):
                stock = cad.Part([target])
                before = _brep(tool)
                rows = [{**sheet('generated', extend=True), NATIVE_GENERATED_EXTENT_ROW: tool.geom_type.name.lower()},
                        {'tool': {'kind': 'plane', 'normal': [0., 0., 1.], 'origin': [0., 0., station]},
                         'extend': True, 'offset': 0.}]
                results = {'generated': SurfaceBody(tool)}
                split = prepare_native_partition(stock, 'stock', ('stock',), 0, rows, results, solve)
                self.assertEqual(split.signatures, ('nn', 'np', 'pn', 'pp'))
                self.assertEqual(split.tools[0].cutter.geom_type, tool.geom_type)
                self.assertAlmostEqual(sum(native_piece_volume(b) for _, b in split.cells), target.volume, delta=3.e-8 * target.volume)
                if expected_inside is not None:
                    self.assertTrue(any(abs(sum(native_piece_volume(b) for k, b in split.cells if k.startswith(side))
                                            - expected_inside) < 3.e-6 for side in ('n', 'p')))
                rows[0] = {**rows[0], NATIVE_GENERATED_EXTENT_ROW: 'extrusion' if expected_inside else 'revolution'}
                with self.assertRaisesRegex(ValueError, 'changed its reviewed generated surface type'):
                    prepare_native_partition(stock, 'stock', ('stock',), 0, rows, results, solve)
                self.assertEqual(_brep(tool), before)

    def test_native_batch_extends_extrusion_independently_for_nonadjacent_stock(self):
        from test_generated_split_body import native_tool, stock as extrusion_stock

        first = extrusion_stock()
        second = first.translate((0., 0., 10.))
        neighbor = cad.Solid.make_box(1., 1., 1., cad.Plane(origin=(30., 0., 0.)))
        stock = cad.Part([first, second, neighbor])
        names = ('lower stock', 'upper stock', 'neighbor')
        row = {**sheet('same tool', extend=True), NATIVE_GENERATED_EXTENT_ROW: 'extrusion'}
        result = prepare_native_batch(stock, 'stock', names, [1, 0], [row], {'same tool': SurfaceBody(native_tool())}, solve)
        self.assertEqual(len(result.partitions), 2)
        limits = []
        for reviewed in result.partitions:
            support = BRepAdaptor_Surface(reviewed.tools[0].cutter.wrapped, True)
            low, high = support.FirstVParameter(), support.LastVParameter()
            self.assertLess(low, stock.solids()[reviewed.target].bounding_box().min.Z)
            self.assertGreater(high, stock.solids()[reviewed.target].bounding_box().max.Z)
            self.assertEqual(reviewed.signatures, ('n', 'p'))
            limits.append((low, high))
        self.assertNotEqual(limits[0], limits[1])
        outcome, keys = result.commit([(0, 'p'), (1, 'n')])
        self.assertEqual(keys, ((0, 'p'), (1, 'n')))
        self.assertTrue(outcome.solids()[-1].is_same(neighbor))

    def test_generated_extension_records_preserve_pinned_face_and_archive(self):
        graph, base, _, rows = native_generated_with_plane()
        stock, names = graph.latest_solid, graph.body_names[base.id]
        split = prepare_native_partition(stock, base.id, names, 0, rows, graph.results, solve)
        description = pack_native_partition(split, rows, names, ['nn', 'pp'])
        step = Feature.create('Generated native partition', 'split_body', description, base.id)
        built = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'generated-partition.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(file) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], NATIVE_BATCH_GENERATED_EXTENT_VERSION)
            restored = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(restored.feature_step(step.id), step)
            self.assertEqual(restored.body_names[step.id], built.body_names[step.id])
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            with zipfile.ZipFile(file, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'native generated extent partition archive'):
                load_snapshot(file)

    def test_short_hinged_sheet_extends_both_planes_without_refitting(self):
        graph, base, roof = roof_graph(width=4., depth=2.)
        stock, source = graph.latest_solid, graph.results[roof.id].shell
        names = graph.body_names[base.id]
        before = _brep(source)
        self.assertTrue(can_extend_hinged_sheet(source))
        with self.assertRaisesRegex(ValueError, 'valid closed pieces'):
            prepare_native_partition(stock, base.id, names, 0, [sheet(roof.id)], graph.results, solve)
        rows = [{**sheet(roof.id, extend=True), HINGED_SHEET_ROW: True}, plane((0., 1., 0.))]
        result = prepare_native_partition(stock, base.id, names, 0, rows, graph.results, solve)
        self.assertEqual(result.signatures, ('nn', 'np', 'pn', 'pp'))
        self.assertAlmostEqual(sum(native_piece_volume(b) for k, b in result.cells if k.startswith('n')), 3700., places=6)
        cutter = result.tools[0].cutter
        self.assertEqual(len(cutter.faces()), 2)
        self.assertGreater(cutter.area, source.area)
        for face in source.faces():
            match, = [f for f in cutter.faces() if f.normal_at().dot(face.normal_at()) > 1.-1.e-9]
            self.assertAlmostEqual((match.center() - face.center()).dot(face.normal_at()), 0., places=8)
        owner_edges = [tuple(face.edges()) for face in cutter.faces()]
        sewn, = [e for e in owner_edges[0] if any(e.is_same(f) for f in owner_edges[1])]
        self.assertGreater(sewn.length, 20.)
        self.assertLess(sewn.center().cross(cad.Vector(0., 1., 0.)).length, 1.e-8)
        self.assertEqual(_brep(source), before)
        recipe = pack_native_partition(result, rows, names, ['np', 'pp'])
        split = Feature.create('Extend hinged surfaces', 'split_body', recipe, base.id)
        built = graph.inserting(len(graph.features), [split])
        with TemporaryDirectory() as loc:
            path = Path(loc, 'hinged-sheets.fcad')
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(path) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], HINGED_SPLIT_ARCHIVE)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(split.id), split)
            self.assertEqual(loaded.body_names[split.id], built.body_names[split.id])
            loaded.set_parameters({'roofheight': '1 mm'})
            self.assertEqual(loaded.body_names[split.id], built.body_names[split.id])
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            with zipfile.ZipFile(path, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'archive'):
                load_snapshot(path)

    def test_rotated_hinge_remains_on_source_axis_and_gaps_are_not_repaired(self):
        graph, _, roof = roof_graph(width=4., depth=2.)
        shell = graph.results[roof.id].shell
        pose = cad.Location((16., 21., -4.), (29., -17., 31.))
        target = graph.latest_solid.solids()[0].moved(pose)
        moved_shell = shell.moved(pose)
        extended = extend_hinged_sheet(moved_shell, target)
        for face in moved_shell.faces():
            match, = [f for f in extended.faces() if f.normal_at().dot(face.normal_at()) > 1.-1.e-9]
            self.assertLess(abs((match.center() - face.center()).dot(face.normal_at())), 1.e-7)
        with self.assertRaisesRegex(ValueError, 'sewn two-plane sheet'):
            extend_hinged_sheet(shell.faces()[0], target)
        disconnected = cad.Shell([shell.faces()[0], shell.faces()[1].translate((0., 0., 3.))])
        self.assertFalse(can_extend_hinged_sheet(disconnected))

    def test_single_split_body_hinged_marker_archives_and_replays_its_named_tool(self):
        graph, base, roof = roof_graph(solid(50.), width=4., depth=2.)
        stock, source = graph.latest_solid, graph.results[roof.id].shell
        names = graph.body_names[base.id]
        with self.assertRaisesRegex(ValueError, 'does not divide'):
            split_body_with_surface(stock, 0, source)
        with self.assertRaisesRegex(ValueError, 'extended sewn planar sheet'):
            split_body_with_surface(stock, 0, source, hinged_sheet_tool=True)
        args = {'target': solid_body_reference(stock.solids(), names, 0),
                'surface_tool': {'kind': 'surface', 'feature_id': roof.id},
                'extend_tool': True, HINGED_SINGLE_TOOL: True}
        step = Feature.create('Single hinged cut', 'split_body', args, base.id)
        built = graph.inserting(len(graph.features), [step])
        self.assertIn(step.id, built.results, built.blocked)
        self.assertEqual(len(built.latest_solid.solids()), 3)
        self.assertTrue(built.latest_solid.solids()[-1].is_same(stock.solids()[-1]))
        self.assertEqual([round(s.volume) for s in sorted(built.latest_solid.solids()[:2], key=lambda s: s.volume)],
                         [3700, 4300])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'single-hinged.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(file) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], HINGED_SINGLE_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id), step)
            self.assertIn(step.id, loaded.with_suppression([roof.id], True).blocked)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            with zipfile.ZipFile(file, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'hinged single splitting tool archive'):
                load_snapshot(file)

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

    def test_mixed_dialog_can_extend_named_spline_and_review_four_pieces(self):
        graph, _, cutter, target, rows = native_spline_with_plane()
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        dialog = owner.open_split_body_mixed()
        self.addCleanup(self.close_owned, dialog)
        dialog.target.setCurrentIndex(dialog.target.findData(target))
        dialog.finite_mode.setChecked(True)
        dialog.catalog.setCurrentIndex(dialog.catalog.findData(rows[0]['tool']))
        self.assertTrue(dialog.extend.isEnabled())
        self.assertFalse(dialog.offset.isEnabled())
        dialog.extend.setChecked(True)
        self.assertTrue(dialog.save_tool(False))
        self.assertEqual(dialog.tools[0][NATIVE_SPLINE_RANGE_ROW], 2)
        self.assertIn('openings kept: 2', dialog.tool_list.item(0).text())
        dialog.catalog.setCurrentIndex(dialog.catalog.findData(rows[1]['tool']))
        self.assertTrue(dialog.save_tool(False))
        self.assertEqual(dialog.piece_list.count(), 4, dialog.note.text())
        dialog.piece_list.item(0).setCheckState(QtCore.Qt.Unchecked)
        self.assertTrue(dialog.ok.isEnabled(), dialog.note.text())
        self.assertIs(manager.parametric_graph, graph)
        dialog.ok.click()
        step = manager.parametric_graph.features[-1]
        self.assertEqual(step.parameters[MIXED_BODY_SPLIT]['tools'], rows)
        editor = owner.edit_feature_settings(step)
        self.addCleanup(self.close_owned, editor)
        self.assertTrue(editor.finite_mode.isChecked())
        self.assertEqual(editor.piece_list.count(), 4)
        self.assertEqual(len(editor.selection()), 3)
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_scene_picked_generated_surface_keeps_native_extent_option_on_reopen(self):
        graph, _, face, rows = native_generated_with_plane()
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        dialog = owner.open_split_body_mixed()
        self.addCleanup(self.close_owned, dialog)
        dialog.target.setCurrentIndex(dialog.target.findData(0))
        dialog.finite_mode.setChecked(True)
        dialog.catalog.setCurrentIndex(dialog.catalog.findData('pick-face'))
        dialog._picking = True
        from unittest.mock import patch
        with patch.object(manager, '_get_face_under_mouse', return_value=(face, None)):
            dialog.scene_click()
        self.assertTrue(dialog.extend.isEnabled())
        self.assertFalse(dialog.offset.isEnabled())
        dialog.extend.setChecked(True)
        self.assertTrue(dialog.save_tool(False))
        self.assertIn('Extended native spline extrusion', dialog.tool_list.item(0).text())
        dialog.catalog.setCurrentIndex(dialog.catalog.findData(rows[1]['tool']))
        self.assertTrue(dialog.save_tool(False))
        self.assertEqual(dialog.piece_list.count(), 4, dialog.note.text())
        dialog.ok.click()
        step = manager.parametric_graph.features[-1]
        self.assertEqual(step.parameters[MIXED_BODY_SPLIT]['tools'], rows)
        editor = owner.edit_feature_settings(step)
        self.addCleanup(self.close_owned, editor)
        editor.tool_list.setCurrentRow(0)
        self.assertTrue(editor.extend.isChecked())
        self.assertFalse(editor.offset.isEnabled())
        self.assertEqual(editor.piece_list.count(), 4)
        editor.reject()
        self.assertTrue(manager.undo_solid())

    def test_hinged_sheet_option_completes_stock_cut_without_applying_preview(self):
        graph, _, roof = roof_graph(width=4., depth=2.)
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        dialog = owner.open_split_body_mixed()
        self.addCleanup(self.close_owned, dialog)
        dialog.finite_mode.setChecked(True)
        dialog.catalog.setCurrentIndex(dialog.catalog.findData({'kind': 'surface', 'feature_id': roof.id}))
        self.assertTrue(dialog.extend.isEnabled())
        self.assertFalse(dialog.offset.isEnabled())
        dialog.extend.setChecked(True)
        self.assertTrue(dialog.save_tool(False))
        self.assertTrue(dialog.tools[0][HINGED_SHEET_ROW])
        self.assertIn('Extended hinged planar sheet', dialog.tool_list.item(0).text())
        self.assertEqual(dialog.piece_list.count(), 2, dialog.note.text())
        self.assertIs(manager.parametric_graph, graph)
        dialog.ok.click()
        step = manager.parametric_graph.features[-1]
        editor = owner.edit_feature_settings(step)
        self.addCleanup(self.close_owned, editor)
        editor.tool_list.setCurrentRow(0)
        self.assertTrue(editor.extend.isChecked())
        self.assertEqual(editor.piece_list.count(), 2, editor.note.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_regular_split_body_dialog_reviews_short_hinged_sheet(self):
        graph, base, roof = roof_graph(width=4., depth=2.)
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        dialog = SplitBodyDialog(manager, owner.window)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.target = 0
        dialog.pick_mode = None
        index = dialog.plane.findData({'kind': 'surface', 'feature_id': roof.id})
        self.assertGreaterEqual(index, 0)
        dialog.plane.setCurrentIndex(index)
        dialog.extend.setChecked(False)
        dialog.update_preview()
        self.assertIsNone(dialog.result_shape)
        self.assertTrue(dialog.extend.isEnabled())
        dialog.extend.setChecked(True)
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertEqual(len(dialog.preview_surface.faces()), 2)
        self.assertEqual(len(dialog.result_shape.solids()), 2)
        self.assertIn('exact hinge', dialog.extend.toolTip())
        self.assertIs(manager.parametric_graph, graph)
        params = dialog.feature_parameters(graph.body_names[base.id])
        self.assertTrue(params[HINGED_SINGLE_TOOL])
        dialog.reject()
        step = Feature.create('Hinged cut', 'split_body', params, base.id)
        built = graph.inserting(len(graph.features), [step])
        manager.install_parametric_graph(built)
        editor = SplitBodyDialog(manager, owner.window, editing=step)
        self.addCleanup(dispose_viewport_test_widget, editor)
        self.assertTrue(editor.extend.isChecked())
        self.assertIsNotNone(editor.result_shape, editor.message.text())
        editor.reject()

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
        self.assertTrue(dialog.extend.isEnabled())
        self.assertFalse(dialog.extend.isChecked())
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

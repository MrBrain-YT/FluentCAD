"""Coaxial rotary Solid Sweep keeps the entire meridian, not just its hull."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.solid_sweep_linear_dialog import open_linear_solid_sweep
from UI.main.solid_sweep_source_picker import path_from_model_edges
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.plane_along_path import sketch_path_references
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_sweep_linear import ALIGN_AXIS, BOOLEAN, LINEAR_SOLID_SWEEP, PERPENDICULAR_ENDS
from UI.model.solid_sweep_rotary_sector import ROTARY_SECTOR, ROTARY_SECTOR_ARCHIVE, rotary_sector_envelope
from test_planar_patch_surface import _brep
from test_parallel_sweep_native import volume
import test_zz_sweep_native_guides as viewport


def profile(outer, *holes):
    def meridian(points):
        return cad.Wire.make_polygon([(radius, 0., z) for radius, z in points], close=True)
    return cad.Face(meridian(outer), [meridian(rim) for rim in holes])


def polar(radius, angle, height=0.):
    theta = math.radians(angle)
    return (radius * math.cos(theta), radius * math.sin(theta), height)


RECTANGLE = ((3., -2.), (9., -2.), (9., 2.), (3., 2.))


class RotarySolidSweepGeometryTest(unittest.TestCase):
    def test_partial_rotated_concave_sector_and_continuous_bore(self):
        outer = ((3., -2.), (9., -2.), (9., 2.), (8., 2.), (8., 0.), (3., 0.))
        hole = ((5., -1.6), (7., -1.6), (7., -.6), (5., -.6))
        location = cad.Pos(7., -3., 9.) * cad.Rot(20., -15., 30.)
        tool = cad.Solid.revolve(profile(outer, hole), 105., cad.Axis.Z).moved(location)
        path = cad.Edge.make_circle(4., start_angle=0., end_angle=130.).moved(location)
        before = _brep(tool)
        result = rotary_sector_envelope(tool, path, path.position_at(0.), .6)
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.solids()), 1)
        # 6x2 lower bar @ r=6 + 1x2 right bar @ r=8.5 − 2x1 hole @ r=6.
        self.assertAlmostEqual(volume(result), (72. + 17. - 12.) * math.radians(183.), delta=1.e-6)
        for radius, degrees, z, inside in ((4.,15.,-1.,True), (6.,144.,-1.,False),
                                            (8.5,160.,1.,True), (4.,149.,1.,False),
                                            (4.,195.,-1.,False), (2.,32.,-1.,False)):
            world = cad.Vertex(*polar(radius, degrees, z)).moved(location).center()
            self.assertEqual(result.is_inside(world), inside)
        radial_caps = [face for face in result.faces() if face.inner_wires()]
        self.assertEqual(len(radial_caps), 2)
        self.assertTrue(all(face.geom_type == cad.GeomType.PLANE for face in radial_caps))
        self.assertEqual(_brep(tool), before)

    def test_reverse_motion_and_complete_angular_union_not_duplicate(self):
        tool = cad.Solid.revolve(profile(RECTANGLE), 90., cad.Axis.Z)
        first_quadrant = cad.Edge.make_circle(5., start_angle=0., end_angle=90.)
        clockwise = rotary_sector_envelope(tool, first_quadrant, first_quadrant.position_at(1.), .5)
        self.assertAlmostEqual(volume(clockwise), 24. * 6. * math.radians(135.), delta=1.e-7)
        self.assertTrue(clockwise.is_inside(polar(5., -36.)))
        self.assertFalse(clockwise.is_inside(polar(5., 120.)))
        long_arc = cad.Edge.make_circle(5., start_angle=0., end_angle=310.)
        whole = rotary_sector_envelope(tool, long_arc, long_arc.position_at(0.), 1.)
        self.assertAlmostEqual(volume(whole), (9.**2 - 3.**2) * math.pi * 4., delta=1.e-7)
        self.assertEqual(len(whole.faces()), 4)
        self.assertTrue(all(whole.is_inside(polar(4., t)) for t in (15., 185., 320.)))
        self.assertFalse(whole.is_inside((1., 0., 0.)))

    def test_refuses_wrong_axis_nonradial_cut_interior_start_and_degenerate_path(self):
        tool = cad.Solid.revolve(profile(RECTANGLE), 100., cad.Axis.Z)
        offset = cad.Edge.make_circle(5., cad.Plane((.5,0,0)), start_angle=0., end_angle=80.)
        with self.assertRaisesRegex(ValueError, 'native coaxial sector'):
            rotary_sector_envelope(tool, offset, offset.position_at(0.), 1.)
        cut_apart = tool.cut(cad.Pos(4.5, 2.5, 0.) * cad.Box(1.5, 2.2, 1.)).solids()[0]
        open_arc = cad.Edge.make_circle(5., start_angle=0., end_angle=90.)
        with self.assertRaisesRegex(ValueError, 'native coaxial sector'):
            rotary_sector_envelope(cut_apart, open_arc, open_arc.position_at(0.), 1.)
        interior = cad.Edge.make_circle(5., start_angle=20., end_angle=110.)
        with self.assertRaisesRegex(ValueError, 'starting on a radial end face'):
            rotary_sector_envelope(tool, interior, interior.position_at(0.), 1.)
        circle = cad.Edge.make_circle(5.)
        with self.assertRaisesRegex(ValueError, 'finite circular arc'):
            rotary_sector_envelope(tool, circle, circle.position_at(0.), 1.)
        with self.assertRaisesRegex(ValueError, 'finite circular arc'):
            rotary_sector_envelope(tool, open_arc, open_arc.position_at(0.), 0.)


def fixture():
    plane = Feature.create('Meridian', 'datum_plane',
                           {'origin': [0,0,0], 'normal': [0,1,0], 'x_dir': [1,0,0]})
    sketch = Feature.create('Tool section', 'planar_sketch',
                            {'points': dict(zip('abcd', map(list, RECTANGLE), strict=True)),
                             'entities': [{'type':'line','points':list('abcda')}]}, plane.id)
    tool = Feature.create('Quarter sector', 'revolve', {
        'profile_index': 0, 'axis_direction':[0,0,1], 'axis_origin':[0,0,0],
        'angle':'sector_span','operation':'new_body'}, sketch.id)
    xy = Feature.create('Path plane', 'datum_plane', {})
    arc = Feature.create('Circular guide', 'planar_sketch', {
        'points': {'p':[5.,0.], 'm':[5./math.sqrt(2.),5./math.sqrt(2.)], 'q':[0.,5.]},
        'entities': [{'type':'arc','points':['p','q','m']}]}, xy.id)
    prefix = FeatureGraph([plane, sketch, tool, xy, arc], {'sector_span':'90 deg','travel':'.5'})
    (key, _edge), = projectable_sketch_curves(prefix.results[arc.id])
    params = {'body':prefix.body_names[tool.id][0], 'fraction':'travel', 'reverse':False,
              'references':sketch_path_references(prefix.results[arc.id], arc.id, key),
              ROTARY_SECTOR:True}
    sweep = Feature.create('Rotary sweep', LINEAR_SOLID_SWEEP, params, tool.id)
    return prefix, tool, arc, sweep


class RotarySolidSweepHistoryTest(unittest.TestCase):
    def test_cut_affects_only_named_stationary_stock_and_retains_original_tool(self):
        from UI.model.legacy_conversion import encode_body

        graph, tool, arc, sweep = fixture()
        source = graph.latest_solid.solids()[0]
        stock = cad.Solid.revolve(profile(((3.,-3.), (10.,-3.), (10.,3.), (3.,3.))), 60., cad.Axis.Z)
        stock = stock.rotate(cad.Axis.Z, 110.)
        neighbor = cad.Solid.make_box(1.,1.,1.).translate((40.,0.,0.))
        aggregate = Feature.create('Tool and stock','frozen_body', {
            'brep':encode_body(cad.Part([source, stock, neighbor]))})
        with_stock = graph.inserting(len(graph.features),[aggregate])
        names = with_stock.body_names[aggregate.id]
        before = with_stock.latest_solid.solids()
        cut = replace(sweep,input_id=aggregate.id,parameters={
            **sweep.parameters,'body':names[0],BOOLEAN:{'kind':'cut','target':names[1]}})
        built = with_stock.inserting(len(with_stock.features),[cut])
        self.assertEqual(built.body_names[cut.id],names)
        after = built.latest_solid.solids()
        self.assertTrue(after[0].is_same(before[0]))
        self.assertTrue(after[2].is_same(before[2]))
        self.assertAlmostEqual(volume(after[1]), 273. * math.radians(60.) - 144. * math.radians(25.), delta=1.e-6)

    def test_model_and_sketch_refs_path_edits_and_archive_gate(self):
        graph, tool, arc, sweep = fixture()
        self.assertEqual(feature_dependencies(sweep), {tool.id, arc.id})
        built = graph.inserting(len(graph.features), [sweep])
        stock, swept = built.latest_solid.solids()
        self.assertTrue(stock.is_same(graph.latest_solid.solids()[0]))
        self.assertAlmostEqual(volume(swept), math.radians(135.) * 144., delta=1.e-7)
        body = graph.latest_solid
        edge_id = next(i for i, edge in enumerate(body.edges()) if edge.geom_type == cad.GeomType.CIRCLE)
        path = path_from_model_edges(body, tool.id, graph.body_names[tool.id], [edge_id],
                                     sphere=False, rotary=True)
        self.assertTrue(path.rotary)
        self.assertEqual([ref['kind'] for ref in path.refs], ['edge','vertex'])
        model_args = {**sweep.parameters, 'references': path.refs}
        rebuilt = built.replacing(replace(sweep, parameters=model_args))
        self.assertAlmostEqual(volume(rebuilt.latest_solid.solids()[-1]), volume(swept), delta=1.e-7)
        built.set_parameters({'sector_span':'90 deg','travel':'.8'})
        self.assertAlmostEqual(volume(built.latest_solid.solids()[-1]), math.radians(162.) * 144., delta=1.e-7)
        blocked = built.with_suppression([arc.id], True)
        self.assertIn(sweep.id, blocked.blocked)
        for extra in ({ALIGN_AXIS:'X'}, {PERPENDICULAR_ENDS:True}, {ROTARY_SECTOR:1}):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, 'Invalid Solid Sweep inputs'):
                graph.inserting(len(graph.features), [replace(sweep, parameters={**sweep.parameters, **extra})])
        with TemporaryDirectory() as where:
            file = Path(where,'rotary.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            loaded = load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(sweep.id),sweep)
            self.assertAlmostEqual(volume(loaded.latest_solid.solids()[-1]),
                                   volume(built.latest_solid.solids()[-1]), delta=1.e-7)
            with ZipFile(file) as original:
                files={name:original.read(name) for name in original.namelist()}
            meta=json.loads(files['manifest.json'])
            self.assertEqual(meta['version'],ROTARY_SECTOR_ARCHIVE)
            meta['version'] -= 1
            files['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as destination:
                for name,data in files.items():
                    destination.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Rotary Solid Sweep archive'):
                load_snapshot(file)


class RotarySolidSweepViewportTest(unittest.TestCase):
    setUpClass = classmethod(viewport.NativeGuideViewportTest.setUpClass.__func__)
    manager_fixture = viewport.NativeGuideViewportTest.fixture

    def test_real_panel_hides_translation_options_and_retains_authored_orientation(self):
        graph, _tool, arc, _sweep = fixture()
        manager = self.manager_fixture(graph)
        owner = SimpleNamespace(action_manager=manager, window=None, selected_body_targets=lambda: (),
                                _direct_model_allowed=lambda: True, report_status=Mock())

        def choose(_owner, dialog):
            dialog.source.paths.setCurrentIndex(dialog.source.paths.findData(arc.id))
            self.assertFalse(dialog.source.curves.item(0).flags() & QtCore.Qt.ItemIsSelectable)
            dialog.direction.setCurrentIndex(dialog.direction.findData(ROTARY_SECTOR))
            dialog.update_preview()
            self.assertFalse(dialog.form.isRowVisible(dialog.extent))
            self.assertFalse(dialog.form.isRowVisible(dialog.translation))
            self.assertTrue(dialog.form.isRowVisible(dialog.fraction))
            self.assertIsNotNone(dialog.candidate, dialog.note.text())
            self.assertIs(manager.parametric_graph, graph)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch('UI.main.solid_sweep_linear_dialog.run_viewport_tool',choose):
            self.assertTrue(open_linear_solid_sweep(owner),owner.report_status.call_args_list)
        result = manager.parametric_graph
        step = result.features[-1]
        self.assertIs(step.parameters[ROTARY_SECTOR],True)
        self.assertIn(step.id,result.results)

        def reopen(_owner,dialog):
            self.assertEqual(dialog.direction.currentData(),ROTARY_SECTOR)
            self.assertIsNotNone(dialog.candidate,dialog.note.text())
            self.assertFalse(dialog.form.isRowVisible(dialog.extent))
            dialog.reject()
            return dialog.result()

        with patch('UI.main.solid_sweep_linear_dialog.run_viewport_tool',reopen):
            self.assertFalse(open_linear_solid_sweep(owner,editing=step))
        self.assertIs(manager.parametric_graph,result)
        self.assertTrue(manager.undo_solid())

"""Reviewed nonconvex polyhedral envelopes and constant-section axial tools."""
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
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT
from PySide6 import QtWidgets

from UI.main.solid_sweep_linear_dialog import open_linear_solid_sweep
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.plane_along_path import sketch_path_references
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_sweep_linear import BOOLEAN, LINEAR_SOLID_SWEEP, PERPENDICULAR_ENDS, linear_sweep_envelope
from UI.model.solid_sweep_translation import (TRANSLATION_ARCHIVE, TRANSLATION_MODE,
                                             axial_prism_translation, polyhedral_translation)
from test_planar_patch_surface import _brep


def l_tool():
    profile = cad.Face(cad.Wire.make_polygon([(0.,0.,0.), (6.,0.,0.), (6.,2.,0.),
                                               (2.,2.,0.), (2.,6.,0.), (0.,6.,0.)], close=True))
    return cad.Solid.extrude(profile, (0.,0.,3.))


def holed_tool():
    outer = cad.Wire.make_polygon([(0.,0.,0.), (8.,0.,0.), (8.,8.,0.), (0.,8.,0.)],close=True)
    inner = cad.Wire.make_polygon([(2.,2.,0.), (6.,2.,0.), (6.,6.,0.), (2.,6.,0.)],close=True)
    return cad.Solid.extrude(cad.Face(outer, [inner]), (0.,0.,2.))


def graph_with_path(shape, *, start=(1.,1.,0.), end=(7.,1.,0.), target=None):
    tool = Feature.create('Tool', 'frozen_body', {'brep': encode_body(shape)})
    features = [tool]
    if target is not None:
        stock = Feature.create('Stationary', 'frozen_body', {'brep': encode_body(cad.Part([shape, target]))})
        # The frozen two-body aggregate deliberately supplies the tool
        # and stationary target with distinct exact lineage.
        features = [stock]
        tool = stock
    plane = Feature.create('Path plane', 'datum_plane', {'origin': [0.,0.,start[2]]})
    line = Feature.create('Guide', 'planar_sketch', {'points': {'p': list(start[:2]), 'q': list(end[:2])},
                           'entities': [{'type': 'line', 'points': ['p','q']}]}, plane.id)
    graph = FeatureGraph([*features, plane, line])
    (key, _), = projectable_sketch_curves(graph.results[line.id])
    params = {'body': graph.body_names[tool.id][0], 'references': sketch_path_references(graph.results[line.id], line.id, key),
              'fraction': 1., 'reverse': False}
    return graph, tool, line, params


class ReviewedTranslationTest(unittest.TestCase):
    def assert_state(self, shape, where, state):
        classifier = BRepClass3d_SolidClassifier(shape.wrapped)
        classifier.Perform(cad.Vertex(*where).center().to_pnt(), 1.e-7)
        self.assertEqual(classifier.State(), state)

    def test_exact_concave_envelope_along_x_and_oblique_against_independent_convex_decomposition(self):
        body = l_tool()
        before = _brep(body)
        swept = polyhedral_translation(body, cad.Vector(3.,0.,0.))
        self.assertAlmostEqual(swept.volume, 114.)
        self.assert_state(swept, (4.,4.,1.), TopAbs_IN)
        self.assert_state(swept, (6.,4.,1.), TopAbs_OUT)
        travel = cad.Vector(2.,1.,1.)
        result = polyhedral_translation(body, travel)
        # Independent decomposition: L profile is union of two boxes.
        first = cad.Solid.make_box(6.,2.,3.)
        second = cad.Solid.make_box(2.,6.,3.)
        alternative = linear_sweep_envelope(first, travel).fuse(linear_sweep_envelope(second, travel))
        self.assertEqual(len(alternative.solids()), 1)
        self.assertAlmostEqual(result.volume, alternative.volume)
        self.assertAlmostEqual(result.volume, 134.)
        self.assertEqual(_brep(body), before)
        pose = cad.Pos(9.,-4.,12.)*cad.Rot(20.,30.,-40.)
        moved = polyhedral_translation(body.moved(pose), cad.Vertex(*travel).moved(pose).center()-cad.Vertex(0.,0.,0.).moved(pose).center())
        self.assertAlmostEqual(moved.volume, result.volume)
        self.assertTrue(all(face.geom_type == cad.GeomType.PLANE for face in moved.faces()))

    def test_through_hole_partial_closure_is_not_convex_hull(self):
        body = holed_tool()
        swept = polyhedral_translation(body, cad.Vector(1.,0.,0.))
        self.assertAlmostEqual(body.volume, 96.)
        self.assertAlmostEqual(swept.volume, 120.)
        self.assert_state(swept, (2.5,4.,1.), TopAbs_IN)
        self.assert_state(swept, (4.5,4.,1.), TopAbs_OUT)
        self.assert_state(swept, (8.5,4.,1.), TopAbs_IN)
        closed = polyhedral_translation(body, cad.Vector(5.,0.,0.))
        self.assertAlmostEqual(closed.volume, 13.*8.*2.)
        self.assert_state(closed, (4.5,4.,1.), TopAbs_IN)

    def test_axial_ellipse_and_ring_keep_cross_section_with_hole(self):
        ellipse = cad.Face(cad.Wire.make_ellipse(5.,3.), [cad.Wire.make_ellipse(2.,1.)])
        body = cad.Solid.extrude(ellipse, (0.,0.,4.))
        for travel in (cad.Vector(0.,0.,3.), cad.Vector(0.,0.,-3.)):
            extended = axial_prism_translation(body, travel)
            self.assertAlmostEqual(extended.volume, ellipse.area*7.)
            self.assert_state(extended, (0.,0.,1.), TopAbs_OUT)
            self.assert_state(extended, (3.,0.,1.), TopAbs_IN)
            caps = [face for face in extended.faces() if face.geom_type == cad.GeomType.PLANE]
            self.assertEqual(len(caps), 2)
            self.assertTrue(all(len(face.inner_wires()) == 1 and len(face.edges()) == 2 for face in caps))
        circle = cad.Face(cad.Wire.make_circle(3.), [cad.Wire.make_circle(1.)])
        tube = cad.Solid.extrude(circle, (0.,0.,3.))
        self.assertAlmostEqual(axial_prism_translation(tube, cad.Vector(0.,0.,4.)).volume, 56.*math.pi)

    def test_transverse_round_prism_keeps_or_closes_exact_lens_holes(self):
        from UI.model.solid_sweep_round_prism import transverse_round_translation

        cap = cad.Face(cad.Wire.make_circle(3.), [cad.Wire.make_circle(1.)])
        tube = cad.Solid.extrude(cap, (0.,0.,3.))
        original = _brep(tube)
        swept = transverse_round_translation(tube, cad.Vector(1.,0.,0.))
        lens = 2.*math.acos(.5)-.5*math.sqrt(3.)
        self.assertAlmostEqual(swept.volume, 3.*(9.*math.pi+6.-lens), places=6)
        self.assert_state(swept, (.5,0.,1.), TopAbs_OUT)
        self.assert_state(swept, (-.5,0.,1.), TopAbs_IN)
        self.assert_state(swept, (3.5,0.,1.), TopAbs_IN)
        closed = transverse_round_translation(tube, cad.Vector(2.5,0.,0.))
        self.assertAlmostEqual(closed.volume, 3.*(9.*math.pi+15.), places=6)
        self.assert_state(closed, (1.,0.,1.), TopAbs_IN)
        self.assertEqual(_brep(tube), original)

    def test_transverse_elliptic_prism_with_two_offset_holes_and_rotated_world_frame(self):
        from UI.model.solid_sweep_round_prism import transverse_round_translation
        import numpy as np

        outer = cad.Wire.make_ellipse(5.,3.)
        hole1 = cad.Wire.make_circle(.7).moved(cad.Pos(2.,0.,0.))
        hole2 = cad.Wire.make_ellipse(1.2,.7).moved(cad.Pos(-2.,0.,0.)*cad.Rot(0.,0.,20.))
        body = cad.Solid.extrude(cad.Face(outer,[hole1,hole2]), (0.,0.,3.))
        travel = cad.Vector(1.,.4,0.)
        result = transverse_round_translation(body, travel)
        # Compare point membership to an independent one-dimensional
        # interval calculation in the source section as t varies.
        def interval(p, center, radii, angle):
            c, s = math.cos(angle), math.sin(angle)
            rotation = np.array([[c,s],[-s,c]])
            q = rotation@(p-center)/radii
            d = rotation@np.asarray(tuple(travel)[:2])/radii
            a, b, cc = d@d, -2.*(q@d), q@q-1.
            disc = b*b-4.*a*cc
            if disc <= 0.:
                return None
            lo,hi = sorted(((-b-math.sqrt(disc))/(2.*a),(-b+math.sqrt(disc))/(2.*a)))
            lo,hi = max(0.,lo), min(1.,hi)
            return (lo,hi) if hi > lo else None
        for x in np.linspace(-5.3,6.3,13):
            for y in np.linspace(-3.3,3.8,11):
                p = np.array([x,y])
                material = interval(p,np.array([0.,0.]),np.array([5.,3.]),0.)
                holes = [interval(p,np.array([2.,0.]),np.array([.7,.7]),0.),
                         interval(p,np.array([-2.,0.]),np.array([1.2,.7]),math.radians(20.))]
                exists = material is not None
                if material is not None:
                    exists = not any(h and h[0] <= material[0]+1.e-10 and h[1] >= material[1]-1.e-10 for h in holes)
                # Grid excludes the exact analytical tangency stations.
                self.assert_state(result,(x,y,1.), TopAbs_IN if exists else TopAbs_OUT)
        pose = cad.Pos(4.,8.,-3.)*cad.Rot(20.,30.,-40.)
        moved_travel = cad.Vertex(*travel).moved(pose).center()-cad.Vertex(0.,0.,0.).moved(pose).center()
        rotated = transverse_round_translation(body.moved(pose), moved_travel)
        self.assertAlmostEqual(rotated.volume,result.volume,places=5)
        with self.assertRaisesRegex(ValueError, 'constant-section prism'):
            transverse_round_translation(body,cad.Vector(1.,0.,1.))

    def test_transverse_mode_is_associative_with_path_fraction(self):
        shape = cad.Solid.extrude(cad.Face(cad.Wire.make_circle(3.),[cad.Wire.make_circle(1.)]), (0.,0.,3.))
        graph, tool, line, args = graph_with_path(shape, start=(1.5,0.,1.), end=(2.5,0.,1.))
        step = Feature.create('Transverse', LINEAR_SOLID_SWEEP, {**args, TRANSLATION_MODE:'transverse_round'},tool.id)
        built = graph.inserting(len(graph.features), [step])
        first = built.latest_solid.solids()[-1]
        half = built.replacing(replace(step,parameters={**step.parameters,'fraction':.5}))
        self.assertLess(half.latest_solid.solids()[-1].volume,first.volume)
        self.assertEqual(built.body_names[step.id],half.body_names[step.id])
        self.assertTrue(built.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))

    def test_guards_refuse_nonprismatic_and_out_of_scope_direction(self):
        body = l_tool()
        original = _brep(body)
        for travel in (cad.Vector(0.,0.,0.), cad.Vector(1.e7,0.,0.)):
            with self.assertRaises(ValueError):
                polyhedral_translation(body, travel)
        with self.assertRaisesRegex(ValueError, 'constant-section prism'):
            axial_prism_translation(body, cad.Vector(1.,1.,2.))
        with self.assertRaisesRegex(ValueError, 'constant-section prism'):
            axial_prism_translation(cad.Solid.make_cone(3.,2.,4.), cad.Vector(0.,0.,3.))
        with self.assertRaisesRegex(ValueError, 'closed straight-edged planar solid'):
            polyhedral_translation(cad.Cylinder(2.,4.).solids()[0], cad.Vector(2.,0.,0.))
        self.assertEqual(_brep(body), original)

    def test_associative_fraction_reverse_and_archive_safe_mode(self):
        graph, tool, line, args = graph_with_path(l_tool(), start=(1.,1.,0.), end=(6.,1.,0.))
        step = Feature.create('Reviewed envelope', LINEAR_SOLID_SWEEP, {**args, TRANSLATION_MODE: 'polyhedral'}, tool.id)
        built = graph.inserting(len(graph.features), [step])
        self.assertAlmostEqual(built.latest_solid.solids()[-1].volume, 150.)
        self.assertTrue(built.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))
        self.assertEqual(built.body_names[step.id][-1], f'body:{step.id}')
        changed = built.replacing(replace(step, parameters={**step.parameters, 'fraction': .5}))
        self.assertAlmostEqual(changed.latest_solid.solids()[-1].volume, 105.)
        reverse = built.replacing(replace(step, parameters={**step.parameters, 'reverse': True}))
        self.assertAlmostEqual(reverse.latest_solid.solids()[-1].volume, 150.)
        self.assertAlmostEqual(reverse.latest_solid.solids()[-1].bounding_box().min.X, -5.)
        with TemporaryDirectory() as loc:
            path, wrong = (Path(loc)/n for n in ('sweep.fcad', 'older.fcad'))
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built, graph_history={'undo': [graph.to_data()], 'redo': []})
            reloaded, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)[-2:]
            self.assertEqual(reloaded.to_data(), built.to_data())
            self.assertEqual(history['undo'], [graph.to_data()])
            with ZipFile(path) as reader, ZipFile(wrong, 'w') as writer:
                for name in reader.namelist():
                    value = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(value)
                        self.assertEqual(manifest['version'], TRANSLATION_ARCHIVE)
                        manifest['version'] = 220
                        value = json.dumps(manifest)
                    writer.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'reviewed Solid Sweep translation'):
                load_snapshot(wrong)
        reloaded.edit(line.id, parameters={**line.parameters, 'points': {'p':[1.,1.], 'q':[4.,1.]}})
        self.assertAlmostEqual(reloaded.latest_solid.solids()[-1].volume, 114.)

    def test_axial_hollow_prism_path_normal_extent_and_retained_hole(self):
        profile = cad.Face(cad.Wire.make_ellipse(5.,3.), [cad.Wire.make_ellipse(2.,1.)])
        body = cad.Solid.extrude(profile, (0.,0.,4.))
        tool = Feature.create('Prismatic tool', 'frozen_body', {'brep': encode_body(body)})
        plane = Feature.create('Path plane', 'datum_plane', {
            'origin': [3.,0.,0.], 'normal': [0.,-1.,0.], 'x_dir': [0.,0.,1.],
        })
        line = Feature.create('Axial guide', 'planar_sketch', {
            'points': {'p':[0.,0.], 'q':['travel',0.]},
            'entities': [{'type':'line','points':['p','q']}],
        }, plane.id)
        graph = FeatureGraph([tool,plane,line], {'travel': '7 mm'})
        (key,_), = projectable_sketch_curves(graph.results[line.id])
        args = {'body':graph.body_names[tool.id][0], 'references':sketch_path_references(graph.results[line.id],line.id,key),
                'fraction':.5, 'reverse':False, TRANSLATION_MODE:'axial_prism'}
        step = Feature.create('Axial full envelope', LINEAR_SOLID_SWEEP, args, tool.id)
        result = graph.inserting(len(graph.features), [step])
        self.assertAlmostEqual(result.latest_solid.solids()[-1].volume, profile.area*7.5)
        clipped = result.replacing(replace(step, parameters={**args, PERPENDICULAR_ENDS:True}))
        wall = clipped.latest_solid.solids()[-1]
        self.assertAlmostEqual(wall.volume, profile.area*3.5)
        self.assert_state(wall, (0.,0.,2.), TopAbs_OUT)
        self.assert_state(wall, (3.,0.,2.), TopAbs_IN)
        self.assertAlmostEqual(wall.bounding_box().max.Z, 3.5)
        self.assertTrue(clipped.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))

    def test_reviewed_cut_changes_only_stationary_target_and_keeps_source(self):
        stock = cad.Solid.make_box(2.,2.,2.,cad.Plane(origin=(6.5, .2, .2)))
        graph, tool, _, args = graph_with_path(l_tool(), start=(1.,1.,0.), end=(6.,1.,0.), target=stock)
        name = graph.body_names[tool.id][1]
        step = Feature.create('Reviewed cut', LINEAR_SOLID_SWEEP,
                              {**args, TRANSLATION_MODE: 'polyhedral', BOOLEAN: {'kind':'cut', 'target':name}}, tool.id)
        result = graph.inserting(len(graph.features), [step])
        self.assertEqual(result.body_names[step.id], graph.body_names[tool.id])
        self.assertTrue(result.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))
        # Choose a stationary box straddling the L lower leg, leaving the
        # narrow portion beyond y=2 and x=7 as one connected remainder.
        self.assertAlmostEqual(result.latest_solid.solids()[1].volume, .6, places=6)


class TranslationDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_real_docked_option_invalidates_preview_and_is_retained_in_edit(self):
        graph, tool, line, _ = graph_with_path(l_tool())
        actor = Mock()
        actor.GetVisibility.return_value = True
        plotter = SimpleNamespace(actors={'main_part': actor}, render=Mock())
        def add_mesh(mesh, name, **kwargs):
            self.assertGreater(mesh.n_cells, 0)
            result = Mock()
            plotter.actors[name] = result
            return result
        plotter.add_mesh = add_mesh
        plotter.remove_actor = lambda name, **kw: plotter.actors.pop(name, None)
        manager = SimpleNamespace(parametric_graph=graph, current_part=graph.latest_solid, plotter=plotter,
                                  active_component_occurrence=None, selected_edge_indices=set(),
                                  selected_sketch_operation_inputs=lambda: (None,()),
                                  install_parametric_graph=Mock())
        owner = SimpleNamespace(action_manager=manager, window=None, selected_body_targets=lambda: (),
                                _direct_model_allowed=lambda: True, report_status=Mock())
        candidates = []
        class Analysis(QtWidgets.QWidget):
            def __init__(self, _manager, parent, **kwargs):
                super().__init__(parent)
            def clear(self):
                pass
            def bind(self, *_):
                pass
            def refresh(self, **_):
                pass
            def pick_face(self):
                return False
        def choose(_owner, dialog):
            self.assertIsNone(dialog.candidate)
            dialog.translation.setCurrentIndex(dialog.translation.findData('axial_prism'))
            dialog.update_preview()
            self.assertIsNone(dialog.candidate)
            dialog.translation.setCurrentIndex(dialog.translation.findData('polyhedral'))
            dialog.update_preview()
            self.assertIsNotNone(dialog.candidate, dialog.note.text())
            self.assertIn('linear-solid-sweep-preview', plotter.actors)
            self.assertIs(manager.parametric_graph, graph)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            candidates.append(dialog.candidate)
            return dialog.result()
        with patch('UI.main.solid_sweep_linear_dialog.SolidPreviewAnalysisPanel', Analysis), patch(
                'UI.main.solid_sweep_linear_dialog.run_viewport_tool', choose):
            self.assertTrue(open_linear_solid_sweep(owner))
        result = candidates[-1]
        step = result.features[-1]
        self.assertEqual(step.parameters[TRANSLATION_MODE], 'polyhedral')
        self.assertNotIn('linear-solid-sweep-preview', plotter.actors)
        manager.install_parametric_graph.assert_called_once_with(result, preserve_camera=True)
        manager.parametric_graph, manager.current_part = result, result.latest_solid
        manager.install_parametric_graph.reset_mock()
        def edit(_owner, dialog):
            self.assertEqual(dialog.translation.currentData(), 'polyhedral')
            dialog.fraction.setValue(.5)
            dialog.update_preview()
            self.assertIsNotNone(dialog.candidate, dialog.note.text())
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            candidates.append(dialog.candidate)
            return dialog.result()
        with patch('UI.main.solid_sweep_linear_dialog.SolidPreviewAnalysisPanel', Analysis), patch(
                'UI.main.solid_sweep_linear_dialog.run_viewport_tool', edit):
            self.assertTrue(open_linear_solid_sweep(owner, editing=step), owner.report_status.call_args_list)
        updated = candidates[-1]
        self.assertEqual(updated.features[-1].id, step.id)
        self.assertEqual(updated.features[-1].parameters[TRANSLATION_MODE], 'polyhedral')
        self.assertEqual(updated.body_names[step.id], result.body_names[step.id])


if __name__ == '__main__':
    unittest.main()

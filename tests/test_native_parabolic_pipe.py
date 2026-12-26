"""One exact parabolic intersection is a certified circular Pipe spine."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.gp import gp_Ax2, gp_Dir, gp_Parab, gp_Pnt
from PySide6 import QtWidgets

from test_sketch_redefine_native_analytic_sections import setup
import test_sketch_scene_constraints as viewport_fixture
from UI.main.pipe_dialog import PipeDialog
from UI.main.shell_language import ShellLanguage
from UI.model.exact_open_cone_section import OPEN_CONE_ARCHIVE
from UI.model.feature_graph import Feature
from UI.model.plane_along_path import native_path_length
from UI.model.sketch_pipe import (
    NATIVE_PARABOLA_PIPE_ARCHIVE, NATIVE_PARABOLA_PIPE_PATH,
    build_pipe_on_edges, native_parabola_section_candidates, native_parabolic_reach,
    pipe_input_edges, pipe_input_id, pipe_prefix,
)
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def synthetic_edge():
    axis = gp_Ax2(gp_Pnt(0., 0., 0.), gp_Dir(0., 0., 1.), gp_Dir(0., 1., 0.))
    return cad.Edge(BRepBuilderAPI_MakeEdge(gp_Parab(axis, 2.), -4., 4.).Edge())


def station(t):
    return cad.Plane((-t, t*t/8., 0.), x_dir=(0., 0., 1.), z_dir=(-1., t/4., 0.))


def define_pipe(graph, receiver, ref, **overrides):
    options = {NATIVE_PARABOLA_PIPE_PATH: True, 'path': [list(ref)], 'size': .2,
               'base_id': graph.latest_solid_id, 'reverse': True, 'percent': 72., 'thickness': .04}
    return Feature.create('Parabolic Pipe', 'pipe', {**options, **overrides}, receiver.id)


class NativeParabolicPipeTest(TestCase):
    def test_exact_spine_geometry_and_native_hollow_sweep_match_normal_sections(self):
        edge = synthetic_edge()
        self.assertEqual(native_parabolic_reach(edge), 4.)
        analytic = 4.*(math.sqrt(2.) + math.asinh(1.))
        self.assertAlmostEqual(native_path_length(edge), analytic, places=10)
        sliced, = pipe_prefix([edge.reversed()], 50.)
        self.assertEqual(sliced.geom_type, cad.GeomType.PARABOLA)
        self.assertLess((sliced.position_at(0.) - station(4.).origin).length, 1.e-9)
        self.assertLess(sliced.position_at(1.).length, 1.e-9)
        self.assertAlmostEqual(native_path_length(sliced), analytic/2., places=9)
        tool = build_pipe_on_edges([edge], native_parabola=True, size=3., thickness=.4,
                                   section_axis=cad.Vector(0., 0., 1.))
        self.assertEqual(len(tool.solids()), 1)
        self.assertTrue(tool.is_valid)
        area = math.pi * (1.5**2 - 1.1**2)
        self.assertAlmostEqual(tool.volume, area * analytic, delta=5.e-5)
        caps = [face for face in tool.faces() if face.geom_type == cad.GeomType.PLANE]
        self.assertEqual(len(caps), 2)
        for t in (-4., 4.):
            plane = station(t)
            cap, = [face for face in caps if (face.center() - plane.origin).length < 1.e-7]
            self.assertAlmostEqual(cap.area, area, places=6)
            self.assertAlmostEqual(abs(cap.normal_at().dot(plane.z_dir)), 1., places=9)
            self.assertEqual(len(cap.inner_wires()), 1)
        for t in (-2.5, 0., 2.5):
            with self.subTest(station=t):
                plane = station(t)
                cutter = cad.Face.make_rect(6., 6., plane)
                section = BRepAlgoAPI_Section(tool.wrapped, cutter.wrapped, False)
                section.Approximation(False)
                section.Build()
                self.assertTrue(section.IsDone())
                loops = cad.Compound(section.Shape()).edges()
                for loop, radius in zip(sorted(loops, key=lambda e: e.length), (1.1, 1.5), strict=True):
                    self.assertTrue(loop.is_closed)
                    distances = [(loop.position_at(i/16.) - plane.origin).length for i in range(17)]
                    self.assertLess(max(abs(r-radius) for r in distances), 5.e-5)

    def test_clearance_guard_rejects_apex_radius_even_for_partial_pipe_and_wrong_recipe(self):
        edge = synthetic_edge()
        for size in (8. - 1.e-7, 8., 8.5):
            for percent in (25., 100.):
                with self.subTest(size=size, percent=percent), self.assertRaisesRegex(ValueError, 'Clearance'):
                    build_pipe_on_edges([edge], native_parabola=True, size=size, percent=percent)
        with self.assertRaisesRegex(ValueError, 'native parabolic'):
            build_pipe_on_edges([edge], size=3.)
        with self.assertRaisesRegex(ValueError, 'complete live parabola'):
            build_pipe_on_edges([edge, edge], native_parabola=True, size=3.)
        recipe = {NATIVE_PARABOLA_PIPE_PATH: True, 'path': [['receiver', 'derived:exact']]}
        for extra in ({'section': 'square'}, {'operation': 'cut'}, {NATIVE_PARABOLA_PIPE_PATH: 1},
                      {'base_id': 'stock', 'body_ids': ['body:stock']},
                      {'path': [['receiver', 'derived:first'], ['receiver', 'derived:second']]}):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, 'complete live parabola'):
                pipe_input_id({**recipe, **extra})

    def test_only_live_complete_named_section_resolves_after_missing_or_detached_witness(self):
        graph, _, _, receiver, _, _, _ = setup('parabola')
        sketch = graph.results[receiver.id]
        choices = native_parabola_section_candidates(receiver.id, sketch)
        self.assertEqual(len(choices), 2)
        ref, edge = max(choices.items(), key=lambda pair: pair[1].length)
        step = define_pipe(graph, receiver, ref)
        with self.assertRaisesRegex(ValueError, 'complete live parabola'):
            pipe_input_edges({**step.parameters, 'path': [list(branch) for branch in choices]},
                             graph.results, graph.body_names)
        resolved, = pipe_input_edges(step.parameters, graph.results, graph.body_names)
        self.assertLess((resolved.position_at(0.) - edge.position_at(1.)).length, 1.e-9)
        name = ref[1].removeprefix('derived:')
        for changed in (
            replace(sketch, unresolved_section_curves=frozenset({name})),
            replace(sketch, linked_edges=(), detached_edges=sketch.linked_edges),
            replace(sketch, reference_section_curves=frozenset()),
            replace(sketch, linked_edges=((name, cad.Edge.make_line((0., 0., 0.), (4., 1., 0.))),)),
        ):
            self.assertNotIn(ref, native_parabola_section_candidates(receiver.id, changed))
            with self.assertRaisesRegex(ValueError, 'Restore the original'):
                pipe_input_edges(step.parameters, {**graph.results, receiver.id: changed}, graph.body_names)
        other, _, _, hyperbola, _, _, _ = setup('hyperbola')
        self.assertFalse(native_parabola_section_candidates(hyperbola.id, other.results[hyperbola.id]))

    def test_redefine_and_archive_preserve_stock_exact_path_name_and_world_position(self):
        graph, _, _, receiver, support, _, _ = setup('parabola')
        neighbor = Feature.create('Independent stock', 'primitive', {
            'type': 'box', 'dimensions': [2., 3., 4.], 'position': [40., 4., -12.],
        }, graph.latest_solid_id)
        graph = graph.inserting(len(graph.features), [neighbor])
        choices = native_parabola_section_candidates(receiver.id, graph.results[receiver.id])
        ref = max(choices, key=lambda candidate: choices[candidate].length)
        pipe = define_pipe(graph, receiver, ref)
        graph = graph.inserting(len(graph.features), [pipe])
        baseline = graph.to_data()
        plan = redefine_sketch_plane(graph, receiver.id, support.id, allow_reorient=True)
        self.assertEqual(plan.fixed_pipes, (pipe.name,))
        self.assertEqual(plan.graph.feature_step(pipe.id), pipe)
        self.assertEqual(graph.to_data(), baseline)
        for model in (graph, plan.graph):
            base = pipe.parameters['base_id']
            bodies = model.results[pipe.id].solids()
            self.assertEqual(model.body_names[pipe.id], (*model.body_names[base], 'body:'+pipe.id))
            self.assertEqual(len(bodies), 3)
            for original, retained in zip(model.results[base].solids(), bodies[:-1], strict=True):
                self.assertTrue(original.is_same(retained))
        before = graph.results[pipe.id].solids()[-1]
        after = plan.graph.results[pipe.id].solids()[-1]
        self.assertLess((before.center() - after.center()).length, 1.e-7)
        self.assertAlmostEqual(before.volume, after.volume, places=7)
        with TemporaryDirectory() as shared:
            path = Path(shared, 'Exact parabolic path.fcad')
            save_snapshot(path, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            with ZipFile(path) as archive:
                files = {member: archive.read(member) for member in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], NATIVE_PARABOLA_PIPE_ARCHIVE)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(), plan.graph.to_data())
            loaded.set_parameters({'shift': '.02 mm'})
            self.assertFalse(loaded.link_issues)
            self.assertEqual(loaded.feature_step(pipe.id).parameters['path'], [list(ref)])
            self.assertEqual(loaded.body_names[pipe.id], graph.body_names[pipe.id])
            self.assertGreater((loaded.results[pipe.id].solids()[-1].center() - after.center()).length, 1.e-3)
            manifest['version'] = OPEN_CONE_ARCHIVE
            files['manifest.json'] = json.dumps(manifest)
            wrong = Path(shared, 'Too old.fcad')
            with ZipFile(wrong, 'w') as archive:
                for member, payload in files.items():
                    archive.writestr(member, payload)
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(wrong, include_feature_graph=True)

    def test_native_russian_parabolic_pipe_preview_cancel_apply_and_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, _, _, _ = setup('parabola')
        choices = native_parabola_section_candidates(receiver.id, graph.results[receiver.id])
        ref = max(choices, key=lambda candidate: choices[candidate].length)
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        manager.sketch_editing = False
        manager.history_edit_id = None
        owner = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(owner.window.deleteLater)
        language = ShellLanguage(owner)
        language.locale = 'Russian'
        baseline = graph.to_data()
        for commit in (False, True):
            panel = PipeDialog(manager, owner.window, translate=language.text)
            self.addCleanup(viewport_fixture.dispose_viewport_test_widget, panel)
            panel.sketch.setCurrentIndex(panel.sketch.findData(receiver.id))
            panel.section_path.setCurrentIndex(panel.section_path.findData([list(ref)]))
            panel.size.setValue(.2)
            panel.reverse.setChecked(True)
            panel.refresh()
            self.assertTrue(panel.ok.isEnabled(), panel.message.text())
            self.assertIn('ветвь параболы', panel.section_path.currentText())
            self.assertEqual(panel.open_conics[ref], NATIVE_PARABOLA_PIPE_PATH)
            self.assertFalse(panel.expand_tangent.isEnabled())
            self.assertEqual(panel.feature.parameters['path'], [list(ref)])
            self.assertTrue(panel.feature.parameters[NATIVE_PARABOLA_PIPE_PATH])
            self.assertEqual(manager.parametric_graph.to_data(), baseline)
            if commit:
                accepted = panel.feature.id
                panel.ok.click()
                self.assertEqual(panel.result(), QtWidgets.QDialog.Accepted)
                manager.install_parametric_graph(panel.candidate)
            else:
                panel.reject()
                self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertIn(accepted, manager.parametric_graph.results)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)

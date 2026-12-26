"""One exact hyperbolic intersection branch can be a circular Pipe spine."""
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
from OCP.gp import gp_Ax2, gp_Dir, gp_Hypr, gp_Pnt
from PySide6 import QtWidgets

from test_sketch_redefine_native_analytic_sections import setup
import test_sketch_scene_constraints as viewport_fixture
from UI.main.pipe_dialog import PipeDialog
from UI.main.shell_language import ShellLanguage
from UI.model.exact_open_cone_section import OPEN_CONE_ARCHIVE
from UI.model.feature_graph import Feature
from UI.model.plane_along_path import native_path_length
from UI.model.sketch_pipe import (
    NATIVE_HYPERBOLA_PIPE_ARCHIVE, NATIVE_HYPERBOLA_PIPE_PATH, NATIVE_PARABOLA_PIPE_PATH,
    build_pipe_on_edges, native_hyperbolic_reach, native_open_conic_section_candidates,
    pipe_input_edges, pipe_input_id, pipe_prefix,
)
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def synthetic(lo=-.85, hi=.85, sign=1):
    curve = gp_Hypr(gp_Ax2(gp_Pnt(0., 0., 0.), gp_Dir(0., 0., 1.), gp_Dir(sign, 0., 0.)), 4., 3.)
    return cad.Edge(BRepBuilderAPI_MakeEdge(curve, lo, hi).Edge())


def station(t, sign=1):
    return cad.Plane((sign*4.*math.cosh(t), sign*3.*math.sinh(t), 0.),
                     x_dir=(0., 0., 1.), z_dir=(sign*4.*math.sinh(t), sign*3.*math.cosh(t), 0.))


def simpson_length(lo, hi):
    panels = 2048
    step = (hi-lo)/panels
    def speed(t):
        return math.hypot(4.*math.sinh(t), 3.*math.cosh(t))
    return step / 3. * (speed(lo) + speed(hi) + sum(
        (4 if i % 2 else 2)*speed(lo+i*step) for i in range(1, panels)))


def candidates(graph, sketch):
    return native_open_conic_section_candidates(sketch.id, graph.results[sketch.id], NATIVE_HYPERBOLA_PIPE_PATH)


def define_pipe(graph, receiver, ref, **overrides):
    options = {NATIVE_HYPERBOLA_PIPE_PATH: True, 'path': [list(ref)], 'size': .2,
               'base_id': graph.latest_solid_id, 'reverse': True, 'percent': 66., 'thickness': .03}
    return Feature.create('Hyperbolic Pipe', 'pipe', {**options, **overrides}, receiver.id)


class NativeHyperbolicPipeTest(TestCase):
    def test_exact_oriented_path_on_either_single_branch_and_verified_hollow_sections(self):
        for sign in (-1, 1):
            with self.subTest(sign=sign):
                edge = synthetic(sign=sign)
                analytic = simpson_length(-.85, .85)
                self.assertAlmostEqual(native_path_length(edge), analytic, places=10)
                directed, = pipe_prefix([edge.reversed()], 50.)
                self.assertEqual(directed.geom_type, cad.GeomType.HYPERBOLA)
                self.assertLess((directed.position_at(0.) - station(.85, sign).origin).length, 1.e-9)
                self.assertLess((directed.position_at(1.) - station(0., sign).origin).length, 1.e-8)
                self.assertAlmostEqual(native_path_length(directed), analytic/2., places=9)
                self.assertEqual(native_hyperbolic_reach(edge), 2.25)
                tool = build_pipe_on_edges([edge], native_hyperbola=True, size=1.8, thickness=.25,
                                           section_axis=cad.Vector(0., 0., 1.))
                self.assertEqual(len(tool.solids()), 1)
                self.assertTrue(tool.is_valid)
                area = math.pi * (.9**2 - .65**2)
                self.assertAlmostEqual(tool.volume, area * analytic, delta=5.e-5)
                for t in (-.85, .85):
                    plane = station(t, sign)
                    cap, = [face for face in tool.faces() if face.geom_type == cad.GeomType.PLANE
                            and (face.center() - plane.origin).length < 1.e-7]
                    self.assertAlmostEqual(cap.area, area, places=6)
                    self.assertAlmostEqual(abs(cap.normal_at().dot(plane.z_dir)), 1., places=9)
                    self.assertEqual(len(cap.inner_wires()), 1)
                for t in (-.55, 0., .55):
                    plane = station(t, sign)
                    cutter = cad.Face.make_rect(4., 4., plane)
                    section = BRepAlgoAPI_Section(tool.wrapped, cutter.wrapped, False)
                    section.Approximation(False)
                    section.Build()
                    self.assertTrue(section.IsDone())
                    loops = cad.Compound(section.Shape()).edges()
                    for loop, radius in zip(sorted(loops, key=lambda e: e.length), (.65, .9), strict=True):
                        self.assertTrue(loop.is_closed)
                        samples = [(loop.position_at(i/16.) - plane.origin).length for i in range(17)]
                        self.assertLess(max(abs(r-radius) for r in samples), 5.e-5)

    def test_full_branch_reach_is_required_even_without_vertex_or_on_partial_pipe(self):
        for spine in (synthetic(), synthetic(.35, .9), synthetic(-.9, -.35, sign=-1)):
            for diameter in (4.5-1.e-7, 4.5, 5.):
                with self.subTest(diameter=diameter, spine=spine), self.assertRaisesRegex(ValueError, 'Clearance'):
                    build_pipe_on_edges([spine], native_hyperbola=True, size=diameter, percent=30.)
        with self.assertRaisesRegex(ValueError, 'one complete live hyperbola'):
            build_pipe_on_edges([synthetic(), synthetic(sign=-1)], native_hyperbola=True, size=1.)
        with self.assertRaisesRegex(ValueError, 'one exact open-conic'):
            build_pipe_on_edges([synthetic()], native_hyperbola=True, native_parabola=True, size=1.)
        recipe = {NATIVE_HYPERBOLA_PIPE_PATH: True, 'path': [['receiver', 'derived:exact']]}
        for extra in ({'section': 'triangular'}, {'operation': 'join'}, {NATIVE_HYPERBOLA_PIPE_PATH: False},
                      {'base_id': 'stock', 'body_ids': ['body:stock']},
                      {'path': [['receiver', 'derived:first'], ['receiver', 'derived:second']]}):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, 'complete live hyperbola'):
                pipe_input_id({**recipe, **extra})
        with self.assertRaisesRegex(ValueError, 'one exact open-conic'):
            pipe_input_id({**recipe, NATIVE_PARABOLA_PIPE_PATH: True})

    def test_graph_chooses_one_of_two_live_branches_not_neighbor_or_cached_fallback(self):
        graph, _, _, receiver, _, _, _ = setup('hyperbola')
        paths = candidates(graph, receiver)
        self.assertEqual(len(paths), 2)
        (ref, edge), (other, second) = paths.items()
        self.assertGreater((edge.center() - second.center()).length, 1.)
        pipe = define_pipe(graph, receiver, ref)
        resolved, = pipe_input_edges(pipe.parameters, graph.results, graph.body_names)
        self.assertLess((resolved.position_at(0.) - edge.position_at(1.)).length, 1.e-9)
        sketch = graph.results[receiver.id]
        name = ref[1].removeprefix('derived:')
        for changed in (
            replace(sketch, unresolved_section_curves=frozenset({name})),
            replace(sketch, linked_edges=sketch.linked_edges[1:], detached_edges=sketch.linked_edges[:1]),
        ):
            results = {**graph.results, receiver.id: changed}
            self.assertIn(other, native_open_conic_section_candidates(receiver.id, changed, NATIVE_HYPERBOLA_PIPE_PATH))
            with self.assertRaisesRegex(ValueError, 'original complete live hyperbolic'):
                pipe_input_edges(pipe.parameters, results, graph.body_names)

    def test_stationary_redefine_keeps_stock_and_v711_link_responds_to_source_edit(self):
        graph, _, _, receiver, support, _, _ = setup('hyperbola')
        neighbor = Feature.create('Independent stock', 'primitive', {
            'type': 'box', 'dimensions': [2., 4., 3.], 'position': [-30., 8., 4.],
        }, graph.latest_solid_id)
        graph = graph.inserting(len(graph.features), [neighbor])
        ref = next(iter(candidates(graph, receiver)))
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
            self.assertEqual(len(bodies), 3)
            self.assertEqual(model.body_names[pipe.id], (*model.body_names[base], 'body:'+pipe.id))
            for stock, retained in zip(model.results[base].solids(), bodies[:-1], strict=True):
                self.assertTrue(stock.is_same(retained))
        before = graph.results[pipe.id].solids()[-1]
        after = plan.graph.results[pipe.id].solids()[-1]
        self.assertLess((before.center() - after.center()).length, 1.e-7)
        self.assertAlmostEqual(before.volume, after.volume, places=7)
        with TemporaryDirectory() as shared:
            path = Path(shared, 'Exact hyperbolic path.fcad')
            save_snapshot(path, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            with ZipFile(path) as archive:
                files = {member: archive.read(member) for member in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], NATIVE_HYPERBOLA_PIPE_ARCHIVE)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(), plan.graph.to_data())
            loaded.set_parameters({'shift': '.02 mm'})
            self.assertFalse(loaded.link_issues)
            self.assertEqual(loaded.feature_step(pipe.id).parameters['path'], [list(ref)])
            self.assertEqual(loaded.body_names[pipe.id], graph.body_names[pipe.id])
            self.assertGreater((loaded.results[pipe.id].solids()[-1].center() - after.center()).length, 1.e-3)
            manifest['version'] = OPEN_CONE_ARCHIVE
            files['manifest.json'] = json.dumps(manifest)
            wrong = Path(shared, 'Previous open cone version.fcad')
            with ZipFile(wrong, 'w') as archive:
                for member, payload in files.items():
                    archive.writestr(member, payload)
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(wrong, include_feature_graph=True)

    def test_native_russian_hyperbolic_pipe_chooser_rejects_wide_radius_and_one_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, _, _, _ = setup('hyperbola')
        ref = next(iter(candidates(graph, receiver)))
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
            panel.size.setValue(.3)
            panel.refresh()
            self.assertFalse(panel.ok.isEnabled())
            self.assertIn('не подтверждён просвет', panel.message.text())
            panel.size.setValue(.2)
            panel.reverse.setChecked(True)
            panel.refresh()
            self.assertTrue(panel.ok.isEnabled(), panel.message.text())
            self.assertIn('ветвь гиперболы', panel.section_path.currentText())
            self.assertFalse(panel.expand_tangent.isEnabled())
            self.assertTrue(panel.feature.parameters[NATIVE_HYPERBOLA_PIPE_PATH])
            self.assertNotIn(NATIVE_PARABOLA_PIPE_PATH, panel.feature.parameters)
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

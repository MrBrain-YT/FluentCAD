"""A source-local assembly circle is one native closed reference, not a profile."""
from dataclasses import replace
from io import BytesIO
import json
from math import tau
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
from PySide6 import QtCore

from UI.main.assembly_context import AssemblyPointContextDialog
from UI.main.shell_language import ShellLanguage
from UI.model.assembly_context import (
    CONTEXT_ARC_ARCHIVE, CONTEXT_CIRCLE_ARCHIVE, CONTEXT_CIRCLE_METHOD,
    begin_context, eligible_assembly_arcs, eligible_assembly_references, replay_context_circle,
)
from UI.model.external_component import prepare_external_insert, read_external_revision
from UI.model.external_edit_in_place import begin_external_edit, save_reviewed_source
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot
from UI.model.user_coordinate_system import USER_FRAME
from test_assembly_context import source_graph
from test_assembly_context_segment import source_coordinates
from test_external_component_reference import box, save
import test_external_component_edit as viewport_fixture


def fixture_circle(name='Circular drilling envelope'):
    frame = Feature.create('Rotated assembly setup', 'datum_plane', {
        'method':USER_FRAME, 'references':[{'kind':'coordinates', 'point':[0.,0.,0.]}],
        'angles':[14., 'lean', -25.], 'offsets':['lift', 8., -3.],
    })
    circle = Feature.create(name, 'planar_sketch', {
        'points':{'center':['-r/2',6.]},
        'entities':[{'type':'circle','center':'center','radius':'r'}],
    }, frame.id)
    return frame, circle


def assembly(source):
    frame, circle = fixture_circle()
    neighbor = box('Neighbor', (4., 5., 7.))
    parameters = {'lean':'30 deg', 'lift':'1.6 cm', 'r':'0.7 cm'}
    root = FeatureGraph([neighbor, frame, circle], parameters)
    parent, occurrence = prepare_external_insert(root, read_external_revision(source),
                                                  (-21., 5., 17.), (53., -14., 37.))
    return parent, occurrence, frame, circle


class CircleContextModelTest(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()), 'Native source.fcad')
        save(self.path, FeatureGraph([box('Stock', (2., 4., 6.))]))
        self.parent, self.key, self.frame, self.circle = assembly(self.path)

    def save_context(self):
        session = begin_context(self.parent, self.key, self.path)
        staged = session.stage(self.circle.id)
        save_reviewed_source(session, staged)
        return staged, staged.reference_ids[0]

    def verify_circle(self, parent, source, identity, radius):
        (_, world), = projectable_sketch_curves(parent.results[self.circle.id])
        sketch = source.results[identity]
        ((name, local),) = projectable_sketch_curves(sketch)
        self.assertEqual(name, 'context-circle')
        self.assertTrue(local.is_closed and local.is_valid)
        self.assertEqual(local.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(local.radius, radius, places=9)
        self.assertAlmostEqual(local.length, tau*radius, places=8)
        self.assertEqual(sketch.profiles, ())
        samples = (0., .11, .29, .5, .76, .92, 1.)
        expected = source_coordinates(parent.feature_step(self.key),
                                      [tuple(world.position_at(t)) for t in samples])
        np.testing.assert_allclose([tuple(local.position_at(t)) for t in samples],
                                   expected, rtol=0., atol=2.e-8)
        return local

    def test_rotated_source_reopens_with_one_directed_native_circle_and_no_profile(self):
        previous = self.path.read_bytes()
        self.assertNotIn(self.circle.id, eligible_assembly_arcs(self.parent, self.key))
        self.assertIn(self.circle.id, eligible_assembly_references(self.parent, self.key))
        session = begin_context(self.parent, self.key, self.path)
        staged = session.stage(self.circle.id)
        self.assertEqual(self.path.read_bytes(), previous)
        save_reviewed_source(session, staged)
        identity, = staged.reference_ids
        source = source_graph(self.path)
        self.assertEqual(source.feature_step(identity).parameters['method'], CONTEXT_CIRCLE_METHOD)
        self.verify_circle(self.parent, source, identity, 7.)
        self.assertTrue(staged.graph.latest_solid.solids()[0].is_same(self.parent.latest_solid.solids()[0]))
        self.assertEqual(staged.graph.body_names[self.key], self.parent.body_names[self.key])
        self.assertFalse(source.parameters)
        with ZipFile(self.path) as archive:
            self.assertEqual(json.loads(archive.read('manifest.json'))['version'], CONTEXT_CIRCLE_ARCHIVE)

    def test_refresh_changes_cached_fixture_radius_and_seam_pose_only_on_explicit_save(self):
        stage, identity = self.save_context()
        source_bytes = self.path.read_bytes()
        stage.graph.set_parameters({**stage.graph.parameters, 'lean':'-22 deg','lift':'-4 mm','r':'12 mm'})
        self.assertEqual(self.path.read_bytes(), source_bytes)
        (_, cached), = projectable_sketch_curves(source_graph(self.path).results[identity])
        self.assertAlmostEqual(cached.radius, 7.)
        refresh = begin_context(stage.graph, self.key, self.path, refresh=True)
        update = refresh.stage(self.circle.id)
        self.assertEqual(update.reference_ids, (identity,))
        self.assertEqual(self.path.read_bytes(), source_bytes)
        save_reviewed_source(refresh, update)
        self.verify_circle(stage.graph, source_graph(self.path), identity, 12.)
        self.assertIsNone(begin_context(update.graph, self.key, self.path, refresh=True).stage(self.circle.id))

    def test_source_resize_preserves_the_circle_and_3d_include_uses_the_native_edge(self):
        staged, identity = self.save_context()
        edit = begin_external_edit(staged.graph, self.key, self.path)
        self.assertEqual(edit.recipe.protected_datums, (identity,))
        original = edit.graph.feature_step(identity)
        changed = edit.stage((3.,4.,6.))
        save_reviewed_source(edit, changed)
        copied = source_graph(self.path)
        edge = self.verify_circle(self.parent, copied, identity, 7.)
        self.assertAlmostEqual(copied.latest_solid.volume, 72.)
        self.assertEqual(copied.feature_step(identity), original)
        plane = Feature.create('Independent destination', 'datum_plane', {'origin':[0.,0.,42.]})
        graph = copied.inserting(len(copied.features), [plane])
        link, preview = make_sketch_link('include', 'sketch_curve', identity, graph.results[identity], 0,
                                graph.body_names.get(identity, ()), graph.results[plane.id])
        self.assertTrue(preview.edges[0][1].is_closed)
        use = Feature.create('Included reference', 'planar_sketch', {'entities':[], 'links':[link]}, plane.id)
        projected = graph.inserting(len(graph.features), [use])
        (_, included), = projected.results[use.id].spatial_edges
        self.assertTrue(included.is_closed)
        for t in (0., .25, .66):
            self.assertLess((included.position_at(t) - edge.position_at(t)).length, 1.e-9)
        self.assertFalse(projected.results[use.id].profiles)

    def test_never_overwrite_a_circle_with_an_open_arc_and_reject_obsolete_headers(self):
        staged, _ = self.save_context()
        old = self.path.read_bytes()
        arc = replace(self.circle, parameters={
            'points':{'a':[4.,0.], 'b':[0.,4.], 'c':[-4.,0.]},
            'entities':[{'type':'arc','points':['a','b','c']}],
        })
        changed = staged.graph.replacing(arc)
        self.assertIn(arc.id, eligible_assembly_arcs(changed,self.key))
        with self.assertRaisesRegex(ValueError,'changed its geometry type'):
            begin_context(changed,self.key,self.path,refresh=True).stage(arc.id)
        self.assertEqual(self.path.read_bytes(), old)
        with ZipFile(BytesIO(old)) as archive:
            contents = {name:archive.read(name) for name in archive.namelist()}
        manifest = json.loads(contents['manifest.json'])
        manifest['version'] = CONTEXT_ARC_ARCHIVE
        old_archive = self.path.with_name('Wrong version.fcad')
        with ZipFile(old_archive,'w') as archive:
            archive.writestr('manifest.json',json.dumps(manifest))
            for name, payload in contents.items():
                if name != 'manifest.json':
                    archive.writestr(name,payload)
        with self.assertRaisesRegex(ValueError,'construction archive'):
            load_snapshot(old_archive,include_feature_graph=True)

    def test_equal_shape_with_a_different_ordered_seam_or_radius_is_invalid_cache(self):
        _, identity = self.save_context()
        step = source_graph(self.path).feature_step(identity)
        center, radial, normal, radius = step.parameters['local_circle']
        for altered in (
            [center, [-n for n in radial], normal, radius],
            [center, radial, [-n for n in normal], radius],
            [center, radial, normal, 2*radius],
            [center, radial, normal, float('inf')],
            [center, radial, normal, True],
        ):
            with self.subTest(radial=altered[1], radius=altered[3]):
                invalid = replace(step, parameters={**step.parameters, 'local_circle':altered})
                with self.assertRaisesRegex(ValueError,'assembly context circle'):
                    replay_context_circle(invalid)

    def test_multi_entity_and_wrong_unit_sketches_are_not_selected(self):
        extra = {'type':'line', 'points':['a','b']}
        parameters = {**self.circle.parameters, 'points':{
            **self.circle.parameters['points'], 'a':[0.,1.], 'b':[3.,1.],
        }, 'entities':[*self.circle.parameters['entities'],extra]}
        multi = replace(self.circle, parameters=parameters)
        changed = self.parent.replacing(multi)
        self.assertIn(multi.id, changed.results)
        self.assertNotIn(multi.id, eligible_assembly_references(changed,self.key))
        self.parent.set_parameters({**self.parent.parameters,'r':'7 deg'})
        self.assertNotIn(self.circle.id, eligible_assembly_references(self.parent,self.key))
        with self.assertRaisesRegex(ValueError,'missing or unsupported'):
            begin_context(self.parent,self.key,self.path).stage(self.circle.id)


class CircleContextReviewTest(TestCase):
    setUpClass = classmethod(viewport_fixture.NativeExternalEditTest.setUpClass.__func__)
    setUp = viewport_fixture.NativeExternalEditTest.setUp
    action_names = viewport_fixture.NativeExternalEditTest.action_names

    def test_preview_draws_a_closed_nonpickable_loop_and_cancel_does_not_save(self):
        graph, key, _, circle = assembly(self.source)
        self.manager.install_parametric_graph(graph,reset_history=True)
        original = self.source.read_bytes()
        session = begin_context(graph,key,self.source)
        choices = eligible_assembly_references(graph,key)
        language = ShellLanguage(self.owner)
        language.locale = 'Russian'
        dialog = AssemblyPointContextDialog(self.owner,session,choices,language.text)
        self.addCleanup(dialog.deleteLater)
        dialog.pick.setCurrentIndex(dialog.pick.findData(circle.id))
        self.assertTrue(dialog.save.isEnabled())
        self.assertIn('радиус 7', dialog.details.text())
        actor = self.manager.plotter.actors[dialog.arc_marker]
        self.assertFalse(actor.GetPickable())
        vertices = actor.mapper.dataset.points
        np.testing.assert_allclose(vertices[0], vertices[-1], atol=1.e-8)
        np.testing.assert_allclose(np.linalg.norm(vertices - np.array(tuple(choices[circle.id][1].arc_center)),axis=1),
                                   7., atol=2.e-6)
        dialog.reject()
        dialog.clear_marker()
        self.assertNotIn(dialog.arc_marker, self.manager.plotter.actors)
        self.assertEqual(self.source.read_bytes(), original)

    def test_browser_save_reports_reference_and_one_assembly_undo_does_not_rewrite_source(self):
        graph, key, _, circle = assembly(self.source)
        occurrence = graph.feature_step(key).parameters['occurrence']
        self.owner.documents.documents = []
        self.manager.install_parametric_graph(graph, reset_history=True)
        original = self.source.read_bytes()
        reviewed = []

        def accept_circle():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, AssemblyPointContextDialog):
                dialog.pick.setCurrentIndex(dialog.pick.findData(circle.id))
                reviewed.append(dialog.candidate)
                if dialog.save.isEnabled() and reviewed[-1] is not None:
                    dialog.save.click()
                    return
            if dialog is not None:
                dialog.reject()

        timer = QtCore.QTimer(singleShot=True)
        timer.timeout.connect(accept_circle)
        timer.start(0)
        try:
            with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(self.source),'')):
                result = self.owner.run_browser_command(f'external_component:create_context:{occurrence}')
        finally:
            timer.stop()

        self.assertTrue(result, self.owner.report_status.call_args_list)
        (candidate,) = reviewed
        self.assertIn('context references', self.owner.report_status.call_args.args[0])
        self.assertNotIn('assembly-context-reviewed-arc', self.manager.plotter.actors)
        revised = self.source.read_bytes()
        self.assertNotEqual(original, revised)
        identity, = candidate.reference_ids
        self.assertEqual(source_graph(self.source).feature_step(identity).parameters['anchor'], circle.id)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), graph.to_data())
        self.assertEqual(self.source.read_bytes(), revised)

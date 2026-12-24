"""A native circular assembly reference keeps its sweep in source coordinates."""

from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.main.assembly_context import AssemblyPointContextDialog
from UI.model.assembly_context import (
    CONTEXT_ARC_ARCHIVE, CONTEXT_ARC_METHOD, CONTEXT_SEGMENT_ARCHIVE,
    begin_context, eligible_assembly_arcs, eligible_assembly_references,
)
from UI.model.external_component import prepare_external_insert, read_external_revision
from UI.model.external_edit_in_place import begin_external_edit, save_reviewed_source
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot
from test_assembly_context import source_graph
from test_assembly_context_segment import construction_segment, source_coordinates
from test_external_component_reference import box, save
import test_external_component_edit as viewport_fixture


POINTS = ((31.,-11.,25.),(27.,-11.,25.),(29.,-9.,25.))


def construction_arc():
    return Feature.create('Assembly access arc','spatial_sketch',{
        'groups':[{'id':'sweep','curve':'arc','points':[list(point) for point in POINTS]}],
    })


class AssemblyArcContextTest(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.path = Path(folder,'Part.fcad')
        self.part = FeatureGraph([box('Stock',(2.,4.,6.))])
        save(self.path,self.part)
        self.arc = construction_arc()
        self.segment = construction_segment()
        root = FeatureGraph([box('Neighbor',(5.,7.,9.),(80.,20.,2.)),self.arc,self.segment])
        self.parent,self.key = prepare_external_insert(root,read_external_revision(self.path),
                                                       (21.,-16.,7.),(52.,-17.,33.))

    def test_major_arc_preserves_radius_sweep_and_identity_through_source_edit_and_reopen(self):
        prior = self.path.read_bytes()
        session = begin_context(self.parent,self.key,self.path)
        self.assertEqual(set(eligible_assembly_arcs(self.parent,self.key)),{self.arc.id})
        expected, = [value for _,value in eligible_assembly_arcs(self.parent,self.key).values()]
        self.assertAlmostEqual(expected.length,3.*np.pi,places=8)
        stage = session.stage_many((self.segment.id,self.arc.id))
        line,arc = stage.reference_ids
        self.assertEqual(stage.kinds,('spatial_sketch','spatial_sketch'))
        self.assertEqual(prior,self.path.read_bytes())
        save_reviewed_source(session,stage)
        source = source_graph(self.path)
        feature = source.feature_step(arc)
        self.assertEqual(feature.parameters['method'],CONTEXT_ARC_METHOD)
        self.assertTrue(stage.graph.latest_solid.solids()[0].is_same(self.parent.latest_solid.solids()[0]))
        (stable_key, curve), = projectable_sketch_curves(source.results[arc])
        samples = (0.,.13,.5,.82,1.)
        world = [tuple(expected.position_at(t)) for t in samples]
        local = source_coordinates(self.parent.feature_step(self.key),world)
        self.assertEqual(curve.geom_type,cad.GeomType.CIRCLE)
        self.assertAlmostEqual(curve.radius,expected.radius,places=8)
        np.testing.assert_allclose([tuple(curve.position_at(t)) for t in samples],local,atol=2.e-8)
        with ZipFile(self.path) as archive:
            self.assertEqual(json.loads(archive.read('manifest.json'))['version'],CONTEXT_ARC_ARCHIVE)
        edit = begin_external_edit(stage.graph,self.key,self.path)
        self.assertEqual(edit.recipe.protected_datums,(line,arc))
        changed = edit.stage((3.,4.,6.))
        save_reviewed_source(edit,changed)
        current = source_graph(self.path)
        name,_ = projectable_sketch_curves(current.results[arc])[0]
        self.assertEqual(name,stable_key)
        self.assertEqual(current.feature_step(arc),feature)
        self.assertAlmostEqual(current.latest_solid.volume,72.,places=8)

    def test_refresh_refuses_to_replace_arc_with_a_line_and_old_header_is_rejected(self):
        session = begin_context(self.parent,self.key,self.path)
        staged = session.stage(self.arc.id)
        save_reviewed_source(session,staged)
        old_bytes = self.path.read_bytes()
        stale_arc = replace(self.arc,parameters=construction_segment().parameters)
        changed = staged.graph.replacing(stale_arc)
        with self.assertRaisesRegex(ValueError,'changed its geometry type'):
            begin_context(changed,self.key,self.path,refresh=True).stage(self.arc.id)
        self.assertEqual(self.path.read_bytes(),old_bytes)
        with ZipFile(self.path) as archive:
            files = {name:archive.read(name) for name in archive.namelist()}
        manifest = json.loads(files['manifest.json'])
        manifest['version'] = CONTEXT_SEGMENT_ARCHIVE
        files['manifest.json'] = json.dumps(manifest)
        older = self.path.with_name('Old assembly arc.fcad')
        with ZipFile(older,'w') as archive:
            for name,payload in files.items():
                archive.writestr(name,payload)
        with self.assertRaisesRegex(ValueError,'construction archive'):
            load_snapshot(older,include_feature_graph=True)


class AssemblyArcReviewTest(TestCase):
    setUpClass = classmethod(viewport_fixture.NativeExternalEditTest.setUpClass.__func__)
    setUp = viewport_fixture.NativeExternalEditTest.setUp
    action_names = viewport_fixture.NativeExternalEditTest.action_names

    def test_arc_preview_is_not_a_chord_and_cancel_leaves_source_untouched(self):
        arc = construction_arc()
        root = FeatureGraph([box('Assembly stock',(3.,5.,7.)),arc])
        graph,key = prepare_external_insert(root,read_external_revision(self.source),(9.,12.,3.),(20.,-15.,30.))
        self.manager.install_parametric_graph(graph,reset_history=True)
        prior = self.source.read_bytes()
        context = begin_context(graph,key,self.source)
        choices = eligible_assembly_references(graph,key)
        dialog = AssemblyPointContextDialog(self.owner,context,choices,lambda value:value)
        self.addCleanup(dialog.deleteLater)
        actor = self.manager.plotter.actors[dialog.arc_marker]
        self.assertFalse(actor.GetPickable())
        points = actor.mapper.dataset.points
        self.assertEqual(len(points),49)
        expected = choices[arc.id][1]
        np.testing.assert_allclose((points[0],points[24],points[-1]),
                                   [tuple(expected.position_at(t)) for t in (0.,.5,1.)],atol=3.e-6)
        self.assertGreater(np.linalg.norm(points[24]-(points[0]+points[-1])*.5),1.)
        self.assertIn('through',dialog.details.text())
        dialog.reject()
        dialog.clear_marker()
        self.assertNotIn(dialog.arc_marker,self.manager.plotter.actors)
        self.assertEqual(self.source.read_bytes(),prior)

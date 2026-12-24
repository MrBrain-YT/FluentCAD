"""A native assembly line stays finite, linked, and reviewed in the source part."""

import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.main.assembly_context import AssemblyPointContextDialog
from UI.model.assembly_context import (
    CONTEXT_SEGMENT_ARCHIVE, CONTEXT_SEGMENT_METHOD, begin_context, eligible_assembly_segments,
    eligible_assembly_references,
)
from UI.model.external_component import external_pose, prepare_external_insert, prepare_external_update, read_external_revision
from UI.model.external_edit_in_place import begin_external_edit, save_reviewed_source
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot
from test_assembly_context import point, source_graph
from test_external_component_reference import box, save
import test_external_component_edit as viewport_fixture


ENDPOINTS = ((31., -11., 25.), (38., -7., 28.))


def construction_segment(points=ENDPOINTS):
    return Feature.create('Assembly bracket guide','spatial_sketch',{
        'groups':[{'id':'guide','curve':'line','points':[list(p) for p in points]}],
    })


def source_coordinates(feature,points):
    frame = np.asarray(external_pose(feature.parameters)).reshape(3,4)
    return np.array([np.linalg.solve(frame[:,:3],np.asarray(point)-frame[:,3]) for point in points])


class AssemblyContextSegmentTest(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.path = Path(folder,'Source.fcad')
        self.part = FeatureGraph([box('Source stock',(2.,4.,6.))])
        save(self.path,self.part)
        self.segment = construction_segment()
        self.witness = point((17.,13.,9.))
        self.root = FeatureGraph([box('Assembly stock',(3.,5.,7.),(60.,15.,9.)),self.segment,self.witness])
        self.parent,self.key = prepare_external_insert(self.root,read_external_revision(self.path),
                                                       (13.,-7.,24.),(21.,32.,-57.))

    def test_source_line_is_exact_finite_and_preserved_by_in_place_size_edit(self):
        original = self.path.read_bytes()
        session = begin_context(self.parent,self.key,self.path)
        candidate = session.stage_many((self.segment.id,self.witness.id))
        self.assertEqual(candidate.kinds,('spatial_sketch','datum_point'))
        line, datum = candidate.reference_ids
        expected = source_coordinates(self.parent.feature_step(self.key),ENDPOINTS)
        np.testing.assert_allclose(candidate.local_geometry[0],expected,atol=2.e-9)
        self.assertEqual(candidate.point_ids,(datum,))
        self.assertTrue(candidate.graph.latest_solid.solids()[0].is_same(self.parent.latest_solid.solids()[0]))
        self.assertEqual(self.path.read_bytes(),original)
        save_reviewed_source(session,candidate)
        restored = source_graph(self.path)
        line_step = restored.feature_step(line)
        self.assertEqual(line_step.parameters['method'],CONTEXT_SEGMENT_METHOD)
        with patch('UI.model.external_component.read_source_bytes',side_effect=AssertionError('implicit file read')):
            offline = FeatureGraph.from_data(restored.to_data())
        (name,edge), = projectable_sketch_curves(offline.results[line])
        self.assertEqual(edge.geom_type,cad.GeomType.LINE)
        np.testing.assert_allclose([tuple(edge.position_at(p)) for p in (0.,1.)],expected,atol=2.e-9)
        self.assertAlmostEqual(edge.length,np.linalg.norm(expected[1]-expected[0]),places=9)
        self.assertEqual(json.loads(name),['line',['Start','End']])
        self.assertEqual(offline.latest_solid_id,restored.latest_solid_id)
        with ZipFile(self.path) as archive:
            self.assertEqual(json.loads(archive.read('manifest.json'))['version'],CONTEXT_SEGMENT_ARCHIVE)
        editable = begin_external_edit(candidate.graph,self.key,self.path)
        self.assertEqual(editable.recipe.protected_datums,(line,datum))
        resized = editable.stage((3.,4.,6.))
        save_reviewed_source(editable,resized)
        actual = source_graph(self.path)
        self.assertEqual(actual.feature_step(line),line_step)
        self.assertAlmostEqual(actual.latest_solid.volume,72.,places=8)

    def test_refresh_updates_existing_include_without_replacing_its_curve_id(self):
        session = begin_context(self.parent,self.key,self.path)
        proposed = session.stage(self.segment.id)
        save_reviewed_source(session,proposed)
        source = source_graph(self.path)
        (line,) = proposed.reference_ids
        plane = Feature.create('Consumer plane','datum_plane',{})
        link, preview = make_sketch_link('include','sketch_curve',line,source.results[line],0,None,cad.Plane.XY)
        receiver = Feature.create('Includes the context segment','planar_sketch',{'entities':[],'links':[link]},plane.id)
        source = source.inserting(len(source.features),[plane,receiver])
        expected_name = preview.edges[0][0]
        save(self.path,source)
        parent = prepare_external_update(proposed.graph,self.key,read_external_revision(self.path))
        updated_points = ((34.,-9.,21.),(39.,-3.,30.))
        edited = replace(self.segment,parameters=construction_segment(updated_points).parameters)
        parent = parent.replacing(edited)
        staged = begin_context(parent,self.key,self.path,refresh=True)
        candidate = staged.stage(self.segment.id)
        self.assertEqual(candidate.reference_ids,(line,))
        save_reviewed_source(staged,candidate)
        reloaded = source_graph(self.path)
        self.assertEqual(feature_dependencies(reloaded.feature_step(receiver.id)),{plane.id,line})
        (name,edge), = reloaded.results[receiver.id].linked_edges
        self.assertEqual(name,expected_name)
        expected = source_coordinates(parent.feature_step(self.key),updated_points)
        np.testing.assert_allclose([tuple(edge.position_at(p)) for p in (0.,1.)],expected,atol=2.e-9)
        self.assertIsNone(begin_context(candidate.graph,self.key,self.path,refresh=True).stage(self.segment.id))

    def test_ineligible_followers_and_forged_endpoints_or_legacy_header_fail_closed(self):
        chain = Feature.create('Three endpoints','spatial_sketch',{'points':[[1.,2.,3.],[2.,5.,8.],[9.,6.,10.]]})
        driven = Feature.create('Expression endpoint','spatial_sketch',{'points':[['2*3',0.,1.],[2.,4.,7.]]})
        arc = Feature.create('Arc not supported','spatial_sketch',{'curve':'arc',
                             'points':[[1.,0.,0.],[0.,1.,0.],[-1.,0.,0.]]})
        later = construction_segment(((1.,2.,3.),(7.,9.,11.)))
        graph = self.parent.inserting(1,[chain,driven,arc])
        graph = graph.inserting(len(graph.features),[later])
        self.assertEqual(set(eligible_assembly_segments(graph,self.key)),{self.segment.id})
        session = begin_context(self.parent,self.key,self.path)
        candidate = session.stage(self.segment.id)
        save_reviewed_source(session,candidate)
        live = source_graph(self.path)
        identity = candidate.reference_ids[0]
        step = live.feature_step(identity)
        with self.assertRaisesRegex(ValueError,'occurrence frame'):
            live.replacing(replace(step,parameters={**step.parameters,'local_segment':[[0.,0.,0.],[1.,1.,1.]]}))
        with ZipFile(self.path) as archive:
            entries = {name:archive.read(name) for name in archive.namelist()}
        manifest = json.loads(entries['manifest.json'])
        manifest['version'] = 207
        entries['manifest.json'] = json.dumps(manifest)
        legacy = self.path.with_name('Old context.fcad')
        with ZipFile(legacy,'w') as archive:
            for name,content in entries.items():
                archive.writestr(name,content)
        with self.assertRaisesRegex(ValueError,'construction archive'):
            source_graph(legacy)


class AssemblySegmentReviewTest(TestCase):
    setUpClass = classmethod(viewport_fixture.NativeExternalEditTest.setUpClass.__func__)
    setUp = viewport_fixture.NativeExternalEditTest.setUp
    action_names = viewport_fixture.NativeExternalEditTest.action_names

    def test_picker_previews_the_finite_line_and_cancel_never_saves(self):
        segment = construction_segment()
        root = FeatureGraph([box('Assembly stock',(3.,5.,7.)),segment])
        graph,key = prepare_external_insert(root,read_external_revision(self.source),
                                            (9.,12.,3.),(20.,-15.,30.))
        self.manager.install_parametric_graph(graph,reset_history=True)
        start = self.source.read_bytes()
        session = begin_context(graph,key,self.source)
        dialog = AssemblyPointContextDialog(self.owner,session,eligible_assembly_references(graph,key),lambda text:text)
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.save.isEnabled(),dialog.details.text())
        marker = self.manager.plotter.actors[dialog.segment_marker]
        self.assertFalse(marker.GetPickable())
        np.testing.assert_allclose(marker.mapper.dataset.points,ENDPOINTS,atol=2.e-6)
        self.assertIn('start',dialog.details.text())
        self.assertEqual(dialog.candidate.kinds,('spatial_sketch',))
        dialog.reject()
        dialog.clear_marker()
        self.assertNotIn(dialog.segment_marker,self.manager.plotter.actors)
        self.assertEqual(self.source.read_bytes(),start)

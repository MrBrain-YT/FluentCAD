"""Earlier native planar sketch curves become read-only external context edges."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np

from UI.model.assembly_context import (
    begin_context, eligible_assembly_arcs, eligible_assembly_planar_curves, eligible_assembly_segments,
)
from UI.model.external_component import prepare_external_insert, read_external_revision
from UI.model.external_edit_in_place import save_reviewed_source
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.user_coordinate_system import USER_FRAME
from test_assembly_context import source_graph
from test_assembly_context_segment import source_coordinates
from test_external_component_reference import box, save


def line_on(plane, name='Guide on named plane'):
    return Feature.create(name,'planar_sketch',{
        'points':{'a':[0.,2.],'b':['run',5.]},
        'entities':[{'type':'line','points':['a','b']}],
    },plane.id)


def arc_on(plane):
    return Feature.create('Planar arc reference','planar_sketch',{
        'points':{'start':['run',0.],'end':[0.,'run'],'through':['-run',0.]},
        'entities':[{'type':'arc','points':['start','end','through']}],
    },plane.id)


class PlanarAssemblyContextTest(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.path = Path(folder,'Part.fcad')
        save(self.path,FeatureGraph([box('Part stock',(4.,6.,8.))]))
        self.plane = Feature.create('Oblique root fixture plane','datum_plane',{
            'origin':[3.,-9.,11.],'normal':[0.,.6,.8],'x_dir':[1.,0.,0.],
        })
        self.line,self.arc = line_on(self.plane),arc_on(self.plane)
        self.root = FeatureGraph([box('Assembly stock',(8.,9.,10.)),self.plane,self.line,self.arc],{'run':'2 cm'})
        self.parent,self.key = prepare_external_insert(self.root,read_external_revision(self.path),
                                                       (24.,7.,-4.),(23.,31.,-57.))

    def test_rotated_planar_line_and_major_arc_copy_exactly_to_the_source_frame(self):
        self.assertEqual(set(eligible_assembly_segments(self.parent,self.key)),{self.line.id})
        self.assertEqual(set(eligible_assembly_arcs(self.parent,self.key)),{self.arc.id})
        session = begin_context(self.parent,self.key,self.path)
        safe = self.path.read_bytes()
        candidate = session.stage_many((self.arc.id,self.line.id))
        self.assertEqual(self.path.read_bytes(),safe)
        save_reviewed_source(session,candidate)
        saved = source_graph(self.path)
        for authored,identity in zip((self.arc,self.line),candidate.reference_ids,strict=True):
            (_,edge), = projectable_sketch_curves(self.parent.results[authored.id])
            (_,local), = projectable_sketch_curves(saved.results[identity])
            self.assertEqual(edge.geom_type,local.geom_type)
            self.assertFalse(local.is_closed)
            self.assertAlmostEqual(local.length,edge.length,places=8)
            params = (0.,.15,.37,.62,.85,1.)
            expected = source_coordinates(self.parent.feature_step(self.key),
                                          [tuple(edge.position_at(k)) for k in params])
            np.testing.assert_allclose([tuple(local.position_at(k)) for k in params],expected,atol=2.e-8)
        self.assertAlmostEqual(projectable_sketch_curves(saved.results[candidate.reference_ids[0]])[0][1].length,
                               30.*np.pi,places=8)
        candidate.graph.set_parameters({**candidate.graph.parameters,'run':'1.4 cm'})
        refresh = begin_context(candidate.graph,self.key,self.path,refresh=True)
        repaired = refresh.stage_many((self.line.id,self.arc.id))
        self.assertEqual(repaired.reference_ids,candidate.reference_ids)
        save_reviewed_source(refresh,repaired)
        modified = source_graph(self.path)
        edge = projectable_sketch_curves(modified.results[repaired.reference_ids[0]])[0][1]
        self.assertAlmostEqual(edge.radius,14.,places=8)
        self.assertAlmostEqual(edge.length,21.*np.pi,places=8)
        self.assertEqual(set(modified.parameters),set())

    def test_root_coordinate_system_moves_the_reference_through_document_parameters(self):
        frame = Feature.create('Independent rotary fixture','datum_plane',{
            'method':USER_FRAME,'references':[{'kind':'coordinates','point':[0.,0.,0.]}],
            'angles':[0.,'lean','turn'],'offsets':['lift',2.,1.],
        })
        rail = line_on(frame,'Guide in the fixture coordinate system')
        parent = self.parent.inserting(1,[frame,rail],parameters={
            **self.parent.parameters,'lean':'25 deg','turn':'-14 deg','lift':'1.7 cm',
        })
        self.assertIn(rail.id,eligible_assembly_segments(parent,self.key))
        original = begin_context(parent,self.key,self.path)
        staged = original.stage(rail.id)
        save_reviewed_source(original,staged)
        parent = staged.graph
        parent.set_parameters({**parent.parameters,'turn':'33 deg','lift':'2.5 cm'})
        refresh = begin_context(parent,self.key,self.path,refresh=True)
        candidate = refresh.stage(rail.id)
        self.assertEqual(candidate.reference_ids,staged.reference_ids)
        save_reviewed_source(refresh,candidate)
        reopened = source_graph(self.path)
        native = projectable_sketch_curves(reopened.results[candidate.reference_ids[0]])[0][1]
        plane = parent.results[frame.id]
        start = tuple(plane.from_local_coords((0.,2.,0.)))
        end = tuple(plane.from_local_coords((20.,5.,0.)))
        expected = source_coordinates(parent.feature_step(self.key),(start,end))
        np.testing.assert_allclose([tuple(native.position_at(t)) for t in (0.,1.)],expected,atol=3.e-8)

    def test_parameterized_plane_origin_is_a_length_not_a_measured_coordinate(self):
        plane = Feature.create('Raised plane','datum_plane',{'origin':[0.,0.,'rise'],'normal':[0.,0.,1.]})
        rail = line_on(plane)
        moved = self.parent.inserting(1,[plane,rail],parameters={**self.parent.parameters,'rise':'2 cm'})
        edge = eligible_assembly_segments(moved,self.key)[rail.id][1]
        self.assertAlmostEqual(edge.position_at(0.).Z,20.)
        moved.set_parameters({**moved.parameters,'rise':'25 deg'})
        self.assertIn(rail.id,moved.results)
        self.assertNotIn(rail.id,eligible_assembly_segments(moved,self.key))
        original = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError,'missing or unsupported'):
            begin_context(moved,self.key,self.path).stage(rail.id)
        self.assertEqual(self.path.read_bytes(),original)

    def test_face_supported_and_multi_edge_planar_sketches_are_not_guessed(self):
        original = self.root.features[0]
        body = self.root.results[original.id]
        index = next(i for i,face in enumerate(body.faces()) if face.normal_at().Z > .99)
        reference = make_reference(original.id,body,'face',index,self.root.body_names[original.id],body_frame=True)
        support = Feature.create('Root-owned solid face plane','datum_plane',{'face':reference},original.id)
        dependent = line_on(support,'Solid-supported curve')
        multi = Feature.create('Two curve candidates','planar_sketch',{
            'points':{'a':[0.,1.],'b':[4.,1.],'c':[2.,5.]},
            'entities':[{'type':'line','points':['a','b','c']}],
        },self.plane.id)
        nested = self.parent.inserting(len(self.parent.features)-1,[support,dependent,multi])
        self.assertIn(dependent.id,nested.results)
        self.assertIn(multi.id,nested.results)
        self.assertEqual(set(eligible_assembly_planar_curves(nested,self.key,'line')),{self.line.id})
        self.assertEqual(set(eligible_assembly_segments(nested,self.key)),{self.line.id})
        safe = self.path.read_bytes()
        session = begin_context(nested,self.key,self.path)
        with self.assertRaisesRegex(ValueError,'missing or unsupported'):
            session.stage_many((self.line.id,dependent.id))
        self.assertEqual(self.path.read_bytes(),safe)

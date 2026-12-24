"""Assembly context transfers evaluated document geometry, not another file's parameters."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
import numpy as np

from UI.model.assembly_context import begin_context, eligible_assembly_arcs, eligible_assembly_segments
from UI.model.external_component import prepare_external_insert, read_external_revision
from UI.model.external_edit_in_place import save_reviewed_source
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_projection_curves import projectable_sketch_curves
from test_assembly_context import source_graph
from test_assembly_context_segment import source_coordinates
from test_external_component_reference import box, save


def authored_curves():
    line = Feature.create('Document-length rail','spatial_sketch',{'points':[
        ['railX','2 cm','height/2'],['railX + run','2 cm','height'],
    ]})
    arc = Feature.create('Document-length arc','spatial_sketch',{'curve':'arc','points':[
        ['railX + run',0.,'height'],['railX', 'run','height'],
        ['railX - run',0.,'height'],
    ]})
    return line,arc


class ParameterizedAssemblyContextTest(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.path = Path(folder,'Source.fcad')
        self.part = FeatureGraph([box('Source stock',(2.,4.,6.))],{'partWidth':4.})
        save(self.path,self.part)
        self.line,self.arc = authored_curves()
        self.root = FeatureGraph([box('Assembly stock',(3.,5.,7.)),self.line,self.arc],
                                 {'railX':'3 cm','run':'0.8 cm','height':'2 * run'})
        self.parent,self.key = prepare_external_insert(self.root,read_external_revision(self.path),
                                                       (14.,-7.,22.),(22.,31.,-41.))

    def test_current_named_lengths_drive_world_geometry_but_source_stays_offline_until_refresh(self):
        initial = self.path.read_bytes()
        self.assertEqual(set(eligible_assembly_segments(self.parent,self.key)),{self.line.id})
        self.assertEqual(set(eligible_assembly_arcs(self.parent,self.key)),{self.arc.id})
        session = begin_context(self.parent,self.key,self.path)
        staged = session.stage_many((self.line.id,self.arc.id))
        self.assertEqual(self.path.read_bytes(),initial)
        line_id,arc_id = staged.reference_ids
        save_reviewed_source(session,staged)
        previous = source_graph(self.path)
        current_bytes = self.path.read_bytes()
        with patch('UI.model.external_component.read_source_bytes',side_effect=AssertionError('implicit read')):
            independent = FeatureGraph.from_data(previous.to_data())
        self.assertEqual(set(independent.parameters),{'partWidth'})
        base_line = projectable_sketch_curves(independent.results[line_id])[0][1]
        base_arc = projectable_sketch_curves(independent.results[arc_id])[0][1]
        self.assertAlmostEqual(base_line.length,8.*2.**.5,places=8)
        self.assertAlmostEqual(base_arc.radius,8.,places=8)

        # Editing the assembly is not a file save or an implicit refresh.
        staged.graph.set_parameters({**staged.graph.parameters,'run':'1.2 cm'})
        self.assertEqual(self.path.read_bytes(),current_bytes)
        refresh = begin_context(staged.graph,self.key,self.path,refresh=True)
        updated = refresh.stage_many((self.arc.id,self.line.id))
        self.assertEqual(updated.reference_ids,(line_id,arc_id))
        self.assertTrue(updated.graph.latest_solid.solids()[0].is_same(staged.graph.latest_solid.solids()[0]))
        self.assertEqual(self.path.read_bytes(),current_bytes)
        save_reviewed_source(refresh,updated)
        source = source_graph(self.path)
        self.assertEqual(set(source.parameters),{'partWidth'})
        self.assertAlmostEqual(source.latest_solid.volume,48.,places=8)
        line = projectable_sketch_curves(source.results[line_id])[0][1]
        arc = projectable_sketch_curves(source.results[arc_id])[0][1]
        self.assertEqual(arc.geom_type,cad.GeomType.CIRCLE)
        self.assertAlmostEqual(arc.radius,12.,places=8)
        expected = source_coordinates(staged.graph.feature_step(self.key),((30.,20.,12.),(42.,20.,24.)))
        np.testing.assert_allclose([tuple(line.position_at(p)) for p in (0.,1.)],expected,atol=2.e-8)
        self.assertIsNone(begin_context(updated.graph,self.key,self.path,refresh=True).stage_many(
            (self.line.id,self.arc.id)))

    def test_measured_aliases_and_angular_expressions_are_not_document_lengths(self):
        plane = Feature.create('Plan','datum_plane',{})
        measure = Feature.create('Measured diameter','planar_sketch',{
            'points':{'p':[0.,0.]},'entities':[{'type':'circle','center':'p','radius':3.}],
            'constraints':[{'kind':'diameter','entities':[['p','@circle:0']],
                            'value':6.,'driven':True,'parameter_name':'measuredDiameter'}],
        },plane.id)
        followers = [
            Feature.create('Reference name from geometry','spatial_sketch',{'points':[
                ['measuredDiameter',0.,1.],[12.,0.,2.],
            ]}),
            Feature.create('Angle mistaken for a distance','spatial_sketch',{'points':[
                ['tilt',4.,3.],[6.,3.,2.],
            ]}),
        ]
        graph = self.parent.inserting(1,[plane,measure,*followers],parameters={**self.parent.parameters,'tilt':'25 deg'})
        self.assertTrue(all(follower.id in graph.results for follower in followers))
        self.assertTrue(all(follower.id not in eligible_assembly_segments(graph,self.key) for follower in followers))
        preview = begin_context(graph,self.key,self.path)
        with self.assertRaisesRegex(ValueError,'missing or unsupported'):
            preview.stage(followers[0].id)

"""Assembly Refresh follows durable 3D group identities, not sketch row numbers."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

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


RAIL = {'id':'long-rail','curve':'line','point_ids':['rail-in','rail-out'],
        'points':[[3.,-6.,7.],['railEnd',-6.,9.]]}
BEND = {'id':'access-bend','curve':'arc','points':[[12.,3.,8.],[7.,3.,8.],[9.5,5.5,8.]]}
OTHER = {'id':'cross-member','curve':'line','points':[[1.,2.,3.],[3.,9.,5.]]}
SPLINE = {'id':'not-a-context-family','curve':'fit_spline',
          'points':[[2.,1.,3.],[5.,2.,8.],[9.,3.,11.]]}


class MulticurveContextTest(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.path = Path(folder,'Similar source part.fcad')
        save(self.path,FeatureGraph([box('Part',(2.,3.,4.))]))
        self.paths = Feature.create('Assembly layout','spatial_sketch',{'groups':[RAIL,BEND,OTHER,SPLINE]})
        root = FeatureGraph([box('Parent',(10.,12.,16.)),self.paths],{'railEnd':'2 cm'})
        self.parent,self.key = prepare_external_insert(root,read_external_revision(self.path),
                                                       (27.,8.,-12.),(42.,21.,-31.))
    def selection(self, parent):
        lines = eligible_assembly_segments(parent,self.key)
        arcs = eligible_assembly_arcs(parent,self.key)
        self.assertEqual(len(lines),2)
        self.assertEqual(len(arcs),1)
        rail, = [identity for identity,(_,edge) in lines.items()
                 if tuple(edge.position_at(0.)) == tuple(RAIL['points'][0])]
        return rail,next(iter(arcs))

    def test_refresh_survives_reordering_and_updates_only_the_chosen_curve(self):
        rail,bend = self.selection(self.parent)
        session = begin_context(self.parent,self.key,self.path)
        staged = session.stage_many((rail,bend))
        save_reviewed_source(session,staged)
        root_bytes = self.path.read_bytes()
        source = source_graph(self.path)
        rail_id,bend_id = staged.reference_ids
        old_bend = source.feature_step(bend_id)
        ordered = replace(self.paths,parameters={'groups':[OTHER,SPLINE,BEND,RAIL]})
        parent = staged.graph.replacing(ordered)
        self.assertEqual(self.selection(parent),(rail,bend))
        self.assertIsNone(begin_context(parent,self.key,self.path,refresh=True).stage_many((bend,rail)))
        self.assertEqual(self.path.read_bytes(),root_bytes)
        parent.set_parameters({'railEnd':'25 mm'})
        refresh = begin_context(parent,self.key,self.path,refresh=True)
        pending = refresh.stage_many((bend,rail))
        self.assertEqual(pending.reference_ids,(rail_id,bend_id))
        self.assertEqual(self.path.read_bytes(),root_bytes)
        save_reviewed_source(refresh,pending)
        reopened = source_graph(self.path)
        self.assertEqual(reopened.feature_step(bend_id),old_bend)
        (_,edge), = projectable_sketch_curves(reopened.results[rail_id])
        actual = [tuple(edge.position_at(t)) for t in (0.,1.)]
        expected = source_coordinates(parent.feature_step(self.key),(RAIL['points'][0],(25.,-6.,9.)))
        np.testing.assert_allclose(actual,expected,atol=2.e-8)
        self.assertEqual(edge.geom_type,cad.GeomType.LINE)

    def test_renamed_or_unkeyed_group_is_not_silently_taken_as_the_old_reference(self):
        rail,bend = self.selection(self.parent)
        session = begin_context(self.parent,self.key,self.path)
        proposed = session.stage_many((rail,bend))
        save_reviewed_source(session,proposed)
        before = self.path.read_bytes()
        for substitute in ({**RAIL,'id':'replacement'}, {key:value for key,value in RAIL.items() if key!='id'}):
            with self.subTest(substitute=substitute):
                changed = replace(self.paths,parameters={'groups':[substitute,BEND,OTHER,SPLINE]})
                graph = proposed.graph.replacing(changed)
                self.assertNotIn(rail,eligible_assembly_segments(graph,self.key))
                with self.assertRaisesRegex(ValueError,'original assembly reference'):
                    begin_context(graph,self.key,self.path,refresh=True).stage_many((rail,bend))
                self.assertEqual(self.path.read_bytes(),before)

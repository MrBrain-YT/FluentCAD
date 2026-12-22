"""Press Pull reviews exact authored Fillet radius laws without replacing the face."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.fillet_face_edit import editable_fillet_face,editable_group_law,grouped_fillet_face
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot,save_snapshot
from test_zz_press_pull_fillet_set import group_model,indexed_rounds
from test_zz_curved_fillet_laws import at_top
from test_sheet_base_flange import archive_version


class VariableFilletFaceModelTest(unittest.TestCase):
    def assert_law_patch(self,graph,feature,group):
        indices=[i for i,owner in indexed_rounds(graph,feature).items() if owner==group]
        self.assertTrue(indices)
        self.assertTrue(any(graph.latest_solid.faces()[i].geom_type==cad.GeomType.BSPLINE for i in indices))
        self.assertTrue(all(any(g==group and patch.is_same(graph.latest_solid.faces()[i])
                                for g,patch in graph.fillet_patch_groups[feature.id]) for i in indices))
        return indices[0]

    def test_variable_and_constant_sets_have_distinct_native_owners_after_rebuild(self):
        graph,feature=group_model(second_variable=True,radius_points=True,with_sibling=True)
        index=self.assert_law_patch(graph,feature,1)
        self.assertEqual(editable_group_law(feature.parameters['edge_groups'][1]),
                         (('radius',),('end_radius',),('radius_points',0,'radius')))
        self.assertIn(0,indexed_rounds(graph,feature).values())
        self.assertIsNone(editable_fillet_face(graph,graph.latest_solid,index))
        changed=deepcopy(feature.parameters)
        changed['edge_groups'][1]['radius_points'][0]['radius']=1.25
        candidate=FeatureGraph.from_data(graph.to_data())
        candidate.edit(feature.id,parameters=changed)
        self.assert_law_patch(candidate,feature,1)
        self.assertLess(candidate.latest_solid.volume,graph.latest_solid.volume)
        self.assertEqual(candidate.body_names[candidate.latest_solid_id],graph.body_names[graph.latest_solid_id])
        self.assertAlmostEqual(candidate.latest_solid.solids()[-1].volume,graph.latest_solid.solids()[-1].volume)
        self.assertEqual(changed['edge_groups'][0],feature.parameters['edge_groups'][0])
        with TemporaryDirectory() as loc:
            path=Path(loc,'fillet-law.fcad')
            save_snapshot(path,candidate.latest_solid,[],[],feature_graph=candidate)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
        self.assert_law_patch(restored,feature,1)
        self.assertAlmostEqual(restored.latest_solid.volume,candidate.latest_solid.volume)
        self.assertEqual(next(f for f in restored.features if f.id==feature.id).parameters,changed)

    def test_ambiguity_is_not_resolved_by_an_equal_radius_or_spline_proximity(self):
        graph,feature=group_model(second_variable=True,radius_points=True)
        index=self.assert_law_patch(graph,feature,1)
        mapping=graph.fillet_patch_groups[feature.id]
        target=graph.latest_solid.faces()[index]
        graph.fillet_patch_groups[feature.id]=tuple(item for item in mapping if not item[1].is_same(target))
        self.assertEqual(grouped_fillet_face(graph,graph.latest_solid,index),(feature,None))
        graph.fillet_patch_groups[feature.id]=(*mapping,(0,target))
        self.assertEqual(grouped_fillet_face(graph,graph.latest_solid,index),(feature,None))

    def test_native_arc_law_survives_archive_and_uses_same_stations(self):
        stock=Feature.create('Stock','frozen_body',{'brep':encode_body(cad.Part([cad.Solid.make_cylinder(8,10,angle=140)]))})
        base=FeatureGraph([stock])
        ref=make_reference(stock.id,base.latest_solid,'edge',at_top(base.latest_solid),base.body_names[stock.id],body_frame=True)
        group={'edges':[ref],'radius':.7,'end_radius':.9,'radius_points':[{'position_percent':42.,'radius':1.25}],
               'arc_radius_law':True,'reviewed_edges':True}
        feature=Feature.create('Arc radius law','fillet',{'edge_groups':[group]},stock.id)
        graph=base.inserting(1,[feature])
        self.assert_law_patch(graph,feature,0)
        with TemporaryDirectory() as loc:
            path=Path(loc,'arc-law.fcad')
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(path),277)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
        self.assert_law_patch(restored,feature,0)
        changed=deepcopy(group)
        changed['end_radius']=1.5
        restored.edit(feature.id,parameters={'edge_groups':[changed]})
        self.assert_law_patch(restored,feature,0)
        self.assertLess(restored.latest_solid.volume,graph.latest_solid.volume)
        self.assertEqual(changed['radius_points'],group['radius_points'])

    def test_constant_toroidal_round_is_measured_by_minor_radius_not_major(self):
        stock=Feature.create('Stock','primitive',{'type':'cylinder','dimensions':[6.,10.]})
        base=FeatureGraph([stock])
        rim=next(i for i,e in enumerate(base.latest_solid.edges()) if e.geom_type==cad.GeomType.CIRCLE)
        ref=make_reference(stock.id,base.latest_solid,'edge',rim,base.body_names[stock.id],body_frame=True)
        feature=Feature.create('Rim round','fillet',{'edge_groups':[{'edges':[ref],'radius':.7}]},stock.id)
        graph=base.inserting(1,[feature])
        torus=next(i for i,f in enumerate(graph.latest_solid.faces()) if f.geom_type==cad.GeomType.TORUS)
        self.assertEqual(grouped_fillet_face(graph,graph.latest_solid,torus),(feature,0))
        graph.edit(feature.id,parameters={'edge_groups':[{'edges':[ref],'radius':1.2}]})
        updated=graph.features[-1]
        torus=next(i for i,f in enumerate(graph.latest_solid.faces()) if f.geom_type==cad.GeomType.TORUS)
        self.assertEqual(grouped_fillet_face(graph,graph.latest_solid,torus),(updated,0))

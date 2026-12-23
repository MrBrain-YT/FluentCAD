"""Publish no approximate fallback when a pinned native spline section is relinked."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad

from UI.model.exact_spline_spline_section import (
    EXACT_SPLINE_SPLINE_SECTION, EXACT_SPLINE_SPLINE_SECTION_ARCHIVE, exact_spline_spline_sections,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.snapshot import load_snapshot,save_snapshot
from test_exact_spline_spline_recovered import pair,point


def fixture():
    caps=pair('split',swap=True)
    bodies=[Feature.create(f'Native spline stock {i+1}','frozen_body',{
        'brep':encode_body(cad.Part([cad.Solid.extrude(cap,(0.,0.,-3.))])),
    }) for i,cap in enumerate(caps)]
    datum=Feature.create('Destination plane','datum_plane',{})
    sketch=Feature.create('Two exact native branches','planar_sketch',{'entities':[]},datum.id)
    graph=FeatureGraph([*bodies,datum,sketch])
    parts=[graph.results[b.id] for b in bodies]
    indices=[max((i for i,f in enumerate(part.faces()) if f.geom_type==cad.GeomType.BEZIER),
                 key=lambda i:part.faces()[i].center().Z) for part in parts]
    return graph,bodies,parts,indices,sketch


class SplineSplineWorkflowTest(unittest.TestCase):
    def test_inferred_native_height_survives_rigid_pose(self):
        a,b=pair(swap=True)
        pose=cad.Location((21.,-18.,12.),(27.,-12.,31.))
        branch,=exact_spline_spline_sections(a.moved(pose),b.moved(pose))
        for t in (0.,.21,.66,1.):
            self.assertLess(branch.distance_to(cad.Vertex(*point(t)).moved(pose)),2.e-7)

    def test_pinned_secondary_face_archive_and_dependency_keys_survive_replay(self):
        graph,bodies,parts,indices,sketch=fixture()
        first,second=bodies
        link,direct=make_face_pair_intersection(first.id,parts[0],graph.body_names[first.id],indices[0],
                                               second.id,parts[1],graph.body_names[second.id],indices[1],
                                               exact_spline_spline=True)
        self.assertEqual(link['direction_mode'],EXACT_SPLINE_SPLINE_SECTION)
        self.assertEqual(len(link['section_topology']),2)
        graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
        feature=graph.feature_step(sketch.id)
        self.assertSetEqual(feature_dependencies(feature),{first.id,second.id,sketch.input_id})
        names=tuple(name for name,edge in direct.edges)
        with TemporaryDirectory() as loc:
            file=Path(loc,'exact-native-pair.fcad')
            save_snapshot(file,graph.latest_solid,[],[],feature_graph=graph)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(sketch.id),feature)
            self.assertEqual(tuple(name for name,edge in loaded.results[sketch.id].linked_edges),names)
            with ZipFile(file) as original:
                files={name:original.read(name) for name in original.namelist()}
            meta=json.loads(files['manifest.json'])
            self.assertEqual(meta['version'],EXACT_SPLINE_SPLINE_SECTION_ARCHIVE)
            meta['version']=508
            files['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as destination:
                for name,data in files.items():
                    destination.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Exact Spline Intersection archive'):
                load_snapshot(file)


class SplineSplineViewportTest(unittest.TestCase):
    def test_exact_checkbox_reviews_two_branches_and_rejects_non_spline_first_pick(self):
        from PySide6 import QtWidgets
        from test_independent_sketch_projection import IndependentSketchProjectionTest
        from test_sketch_scene_constraints import SketchSceneConstraintsTest, dispose_viewport_test_widget

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,bodies,parts,indices,sketch=fixture()
        manager,_=SketchSceneConstraintsTest.viewport(self,sketch,graph)
        owner=IndependentSketchProjectionTest.owner(self,manager)
        self.addCleanup(dispose_viewport_test_widget,owner.window)

        def show(panel):
            panel.session=manager.sketch_modifier
            owner.sketch_modifier_panel=panel
            self.addCleanup(dispose_viewport_test_widget,panel)

        def choose(kind,title,*,allowed):
            wanted=bodies[1].id if title=='Choose the Second Solid' else bodies[0].id
            self.assertIn(wanted,allowed)
            return wanted

        owner.show_sketch_modifier_panel=show
        owner.choose_sketch_link_source=choose
        errors=[]
        owner.report_status=errors.append
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True),errors)
        panel,session=owner.sketch_modifier_panel,manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        checkbox=panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactSplineSpline')
        self.assertIsNotNone(checkbox)
        checkbox.setChecked(True)
        wrong=next(i for i,f in enumerate(parts[0].faces()) if f.geom_type!=cad.GeomType.BEZIER)
        session._picked_source=lambda:wrong
        manager._on_click()
        self.assertIsNone(session.source)
        session._picked_source=lambda:indices[0]
        session._picked_target=lambda:indices[1]
        manager._on_click()
        manager._on_click()
        self.assertEqual(len(session.review_rows),2)
        self.assertEqual(session.preview_link['direction_mode'],EXACT_SPLINE_SPLINE_SECTION)
        self.assertEqual(manager.history_edit_graph.to_data(),graph.to_data())
        panel.apply_button.click()
        result=manager.history_edit_graph
        self.assertEqual(len(result.results[sketch.id].linked_edges),2)
        self.assertEqual(len(result.feature_step(sketch.id).parameters['links']),1)


class SplineSplineDependencyRegression(unittest.TestCase):
    def test_one_branch_disappears_with_both_pinned_faces_live_and_include_blocks(self):
        from UI.model.project_to_surface import _resolve_section_face
        from UI.model.sketch_links import make_sketch_link
        from UI.model.sketch_lost_projections import lost_projections
        from UI.model.sketch_projection_curves import projectable_sketch_curves

        caps=pair('asymmetric_split')
        first,second=[Feature.create(f'Native spline stock {i+1}','frozen_body',{
            'brep':encode_body(cad.Part([cad.Solid.extrude(cap,(0.,0.,-3.))])),
        }) for i,cap in enumerate(caps)]
        move=Feature.create('Reviewed support travel','move',{'translation':[0.,0.,'trim_shift']},second.id)
        plane=Feature.create('Result plane','datum_plane',{})
        sketch=Feature.create('Stable spline branches','planar_sketch',{'entities':[]},plane.id)
        graph=FeatureGraph([first,second,move,plane,sketch],{'trim_shift':'0 mm'})
        bodies=[first,move]
        parts=[graph.results[b.id] for b in bodies]
        indices=[max((i for i,f in enumerate(part.faces()) if f.geom_type==cad.GeomType.BEZIER),
                     key=lambda i:part.faces()[i].center().Z) for part in parts]
        link,original=make_face_pair_intersection(first.id,parts[0],graph.body_names[first.id],indices[0],
                                                  move.id,parts[1],graph.body_names[move.id],indices[1],
                                                  exact_spline_spline=True)
        self.assertEqual(len(original.edges),2)
        graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
        live=graph.results[sketch.id]
        downstream,_=make_sketch_link('include','sketch_curve',sketch.id,live,0,None,live.plane)
        included=Feature.create('Dependent 3D Include','planar_sketch',{'entities':[],'links':[downstream]},plane.id)
        graph=graph.inserting(len(graph.features),[included])
        before=graph.results[included.id].linked_edges[0]
        graph.set_parameters({'trim_shift':'.07 mm'})

        # A rigid native Move keeps both saved references resolvable. The
        # exact section really loses one branch; this is not a broken face
        # ID, deleted support, and not a mocked geometry or emitted edge.
        a,_=_resolve_section_face(link['source_face'],graph.results[first.id],graph.body_names[first.id])
        b,_=_resolve_section_face(link['target_face'],graph.results[move.id],graph.body_names[move.id])
        self.assertEqual(len(exact_spline_spline_sections(a,b)),1)
        lost,=lost_projections(graph,sketch.id)
        self.assertEqual(lost.identifier,link['id'])
        self.assertEqual(tuple(name for name,edge in graph.results[sketch.id].linked_edges),
                         tuple(name for name,edge in original.edges))
        self.assertNotIn(downstream['curve'],dict(projectable_sketch_curves(graph.results[sketch.id])))
        self.assertIn(included.id,graph.blocked)
        self.assertNotIn(included.id,graph.results)
        graph.set_parameters({'trim_shift':'0 mm'})
        self.assertFalse(lost_projections(graph,sketch.id))
        self.assertIn(downstream['curve'],dict(projectable_sketch_curves(graph.results[sketch.id])))
        self.assertNotIn(included.id,graph.blocked)
        after=graph.results[included.id].linked_edges[0]
        self.assertEqual(before[0],after[0])
        for station in (0.,.31,.69,1.):
            self.assertLess((before[1].position_at(station)-after[1].position_at(station)).length,2.e-7)

"""Finite coaxial sketch arcs can cross a real toroidal trim boundary."""
from copy import deepcopy
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_curves,
    rebuild_surface_projection,
)
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_piecewise_torus_closest import (
    PIECEWISE_TORUS_ARC_ARCHIVE, PIECEWISE_TORUS_ARC_CLOSEST, closest_piecewise_torus_arc,
)
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.sketch_trimmed_round_closest import TORUS_CIRCLE_CLOSEST
from UI.model.snapshot import load_snapshot, save_snapshot
import test_piecewise_torus_closest as line_fixture
from test_piecewise_torus_closest import U, V, torus
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version
import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport
import test_zz_sweep_native_guides as frozen_fixture


def arc(first=-.3, last=1.5, height=1., radius=10.):
    return cad.Edge.make_circle(radius, plane=cad.Plane(origin=(0.,0.,height)),
                                start_angle=math.degrees(first), end_angle=math.degrees(last))


def planar_data(curve):
    return {'points': {name: list(curve.position_at(t))[:2]
                       for name,t in zip('amb',(0.,.5,1.),strict=True)},
            'entities': [{'type':'arc','points':list('abm')}]}


def fixture(curve=None):
    stock = frozen_fixture.frozen('Finite torus', cad.Solid.make_torus(
        8., 2., start_angle=math.degrees(V[0]), end_angle=math.degrees(V[1]),
        major_angle=math.degrees(U[1]-U[0])).rotate(cad.Axis.Z,math.degrees(U[0])))
    curve = arc() if curve is None else curve
    frame = Feature.create('Coaxial source plane','datum_plane',
                           {'origin':[0.,0.,curve.position_at(0.).Z]})
    sketch = Feature.create('Trim-crossing arc','planar_sketch',planar_data(curve),frame.id)
    other = Feature.create('Destination plane','datum_plane',{})
    output = Feature.create('Projected arc','planar_sketch',{'entities':[]},other.id)
    graph = FeatureGraph([stock,frame,sketch,other,output])
    (key,_), = named_surface_projection_curves(graph.results[sketch.id])
    index = next(i for i, face in enumerate(graph.results[stock.id].faces()) if face.geom_type==cad.GeomType.TORUS)
    return graph,stock,sketch,output,other,key,index


class ToroidalArcGeometryTest(unittest.TestCase):
    assert_true_path = line_fixture.ToroidalClosestGeometryTest.assert_true_path

    def test_exact_native_meridians_on_both_ends_of_a_parallel_with_plateau(self):
        face, source = torus(), arc()
        before = _brep(face),_brep(source)
        chain = closest_piecewise_torus_arc(source,face)
        self.assertEqual(chain.roles,('start-middle','inside-middle','end-middle'))
        self.assertGreater(chain.pieces[0].domain[0],0.)
        first, middle, last = chain.edges
        self.assertAlmostEqual(first.radius,2.)
        self.assertAlmostEqual(last.radius,2.)
        self.assertAlmostEqual(middle.radius,8.+4./math.sqrt(5.))
        self.assertAlmostEqual(middle.arc_center.Z,2./math.sqrt(5.))
        self.assert_true_path(chain,source,face)
        self.assertEqual((_brep(face),_brep(source)),before)
        pose = cad.Pos(9.,-21.,15.) * cad.Rot(23.,-17.,51.)
        carried = closest_piecewise_torus_arc(source.reversed().moved(pose),face.moved(pose))
        self.assertEqual(carried.roles,chain.roles[::-1])
        self.assert_true_path(carried,source.reversed().moved(pose),face.moved(pose))
        for reversed_edge, forward in zip(carried.edges,reversed(chain.edges),strict=True):
            for t in (0.,.38,.66,1.):
                self.assertLess((reversed_edge.position_at(t)-forward.reversed().moved(pose).position_at(t)).length,1.e-7)

    def test_parallel_sweep_exceeding_pi_is_not_replaced_by_short_complement(self):
        face = torus(u=(-.15,4.4))
        source = arc(-.4,4.58)
        chain = closest_piecewise_torus_arc(source,face)
        self.assertEqual(chain.roles,('start-middle','inside-middle','end-middle'))
        parallel = chain.edges[1]
        self.assertAlmostEqual(parallel.length/parallel.radius,4.55,places=7)
        self.assertGreater(parallel.length/parallel.radius,math.pi)
        self.assert_true_path(chain,source,face)

    def test_equatorial_arc_beyond_azimuth_clamps_keeps_only_the_nonzero_parallel(self):
        face = torus()
        source = arc(-.2,1.6,height=0.,radius=15.)
        path = closest_piecewise_torus_arc(source,face)
        self.assertEqual(path.roles,('inside-middle',))
        self.assertAlmostEqual(path.edges[0].length,7.5)
        self.assert_true_path(path,source,face)

    def test_missing_trim_tie_core_noncoaxial_or_full_source_refuse_the_finite_recipe(self):
        with self.assertRaisesRegex(ValueError,'azimuth boundaries'):
            closest_piecewise_torus_arc(arc(3.2,4.8),torus(u=(0.,1.)))
        with self.assertRaisesRegex(ValueError,'meridian center'):
            closest_piecewise_torus_arc(arc(-.38,.82,height=0.,radius=8.),torus())
        with self.assertRaisesRegex(ValueError,'rotation axis'):
            closest_piecewise_torus_arc(arc().translate((.01,0,0)),torus())
        with self.assertRaisesRegex(ValueError,'open coaxial arc'):
            closest_piecewise_torus_arc(cad.Edge.make_circle(10.,plane=cad.Plane(origin=(0,0,1.))),torus())


class ToroidalArcWorkflowTest(unittest.TestCase):
    def link(self, graph, stock, sketch, key, index, **mode):
        return make_surface_projection(sketch.id,graph.results[sketch.id],key,
                                       stock.id,graph.results[stock.id],index,
                                       graph.body_names[stock.id],closest=True,**mode)

    def test_saved_three_arc_roles_are_part_specific_in_include_and_archive(self):
        graph,stock,sketch,output,other,key,index = fixture()
        link, geometry = self.link(graph,stock,sketch,key,index)
        self.assertEqual(link['direction_mode'],PIECEWISE_TORUS_ARC_CLOSEST)
        roles = ['start-middle','inside-middle','end-middle']
        self.assertEqual(link['section_roles'],roles)
        wrong = deepcopy(link)
        wrong['section_roles'][-1] = 'end-top'
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'boundary roles'):
            rebuild_surface_projection(wrong,graph.results[sketch.id],graph.results[stock.id],graph.body_names[stock.id])
        graph.edit(output.id,parameters={'entities':[],'links':[link]})
        live = graph.results[output.id]
        downstream,_ = make_sketch_link('include','sketch_curve',output.id,live,2,None,live.plane)
        include = Feature.create('Referenced final arc','planar_sketch',{'entities':[],'links':[downstream]},other.id)
        built = graph.inserting(len(graph.features),[include])
        shorten = replace(sketch,parameters=planar_data(arc(last=1.01)))
        invalid = built.replacing(shorten)
        self.assertIn(link['id'],invalid.link_issues[output.id])
        self.assertIn(include.id,invalid.blocked)
        self.assertNotIn(downstream['curve'],dict(projectable_sketch_curves(invalid.results[output.id])))
        recovered = invalid.replacing(sketch)
        self.assertNotIn(include.id,recovered.blocked)
        self.assertFalse(recovered.link_issues.get(output.id))
        names = tuple(name for name,_ in geometry.edges)
        with TemporaryDirectory() as loc:
            file = Path(loc,'closest-torus-arc.fcad')
            save_snapshot(file,recovered.latest_solid,[],[],feature_graph=recovered)
            self.assertEqual(archive_version(file),PIECEWISE_TORUS_ARC_ARCHIVE)
            loaded = load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(tuple(name for name,_ in loaded.results[output.id].linked_edges),names)
            self.assertEqual(loaded.feature_step(output.id).parameters['links'][0]['section_roles'],roles)
            with ZipFile(file) as old:
                entries = {name:old.read(name) for name in old.namelist()}
            meta=json.loads(entries['manifest.json'])
            meta['version']=PIECEWISE_TORUS_ARC_ARCHIVE-1
            entries['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as lower:
                for name,data in entries.items():
                    lower.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'finite toroidal arc Closest Point archive'):
                load_snapshot(file)

    def test_in_trim_legacy_arc_is_unchanged_and_explicit_relink_keeps_new_recipe(self):
        graph,stock,sketch,_,_,key,index = fixture(arc(.6,1.15))
        old,geometry = self.link(graph,stock,sketch,key,index)
        self.assertEqual(old['direction_mode'],TORUS_CIRCLE_CLOSEST)
        self.assertEqual(len(geometry.edges),1)
        self.assertNotIn('section_roles',old)
        moved,rebuilt = self.link(graph,stock,sketch,key,index,preserve_piecewise_torus_arc=True)
        self.assertEqual(moved['direction_mode'],PIECEWISE_TORUS_ARC_CLOSEST)
        self.assertEqual(moved['section_roles'],['inside-middle'])
        self.assertAlmostEqual(rebuilt.edges[0][1].length,geometry.edges[0][1].length,delta=1.e-7)


class ToroidalArcViewportTest(unittest.TestCase):
    def test_scene_shows_toroidal_arc_group_and_preserves_relink_recipe(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,stock,source,output,_,key,index = fixture()
        manager,_ = viewport.SketchSceneConstraintsTest.viewport(self,output,graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self,manager)
        self.addCleanup(viewport.dispose_viewport_test_widget,owner.window)

        def show(panel):
            panel.session=manager.sketch_modifier
            owner.sketch_modifier_panel=panel
            self.addCleanup(viewport.dispose_viewport_test_widget,panel)

        owner.show_sketch_modifier_panel=show
        choices={'sketch_curve':source.id,'projection_face':stock.id}
        owner.choose_sketch_link_source=lambda kind,_title,*,allowed: choices[kind]
        self.assertTrue(owner.start_sketch_surface_projection())
        panel,session=owner.sketch_modifier_panel,manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        before=graph.to_data()
        with patch.object(session,'_picked_source',return_value=key), patch.object(session,'_picked_target',return_value=index):
            session.apply()
            session.apply()
        self.assertEqual(session.preview_link['direction_mode'],PIECEWISE_TORUS_ARC_CLOSEST)
        self.assertEqual(len(session.preview),3)
        row, = session.review_rows
        self.assertEqual(row.pieces,3)
        self.assertEqual([detail.role for detail in row.details],
                         ['start-middle','inside-middle','end-middle'])
        review=panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(),1)
        parent=review.rows.topLevelItem(0)
        self.assertEqual(parent.childCount(),3)
        self.assertIn('Start side boundary',parent.child(0).text(0))
        self.assertIn('Face interior',parent.child(1).text(0))
        self.assertIn('End side boundary',parent.child(2).text(0))
        self.assertTrue(review.rows.itemsExpandable())
        parent.setExpanded(True)
        review.rows.setCurrentItem(parent.child(1))
        self.assertEqual(session.highlighted_section,row.details[1].key)
        self.assertEqual([actor.GetProperty().GetOpacity() for actor in session.preview],[.24,1.,.24])
        review.rows.setCurrentItem(parent)
        self.assertEqual(session.highlighted_section,row.key)
        self.assertTrue(all(actor.GetProperty().GetOpacity()==1. for actor in session.preview))
        review.rows.setCurrentItem(parent.child(2))
        review.clear.click()
        self.assertIsNone(session.highlighted_section)
        self.assertTrue(all(actor.GetProperty().GetOpacity()==1. for actor in session.preview))
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        session.original_mode=PIECEWISE_TORUS_ARC_CLOSEST
        session.original_round_recipe = (
            session.preview_link['section_topology'], session.preview_link['section_roles'],
            session.preview_link.get('section_ring'))
        kept,rebuilt=session._build_link(index,graph,'closest',None)
        self.assertEqual(kept['section_roles'],session.preview_link['section_roles'])
        self.assertEqual(len(rebuilt.edges),3)
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        panel.apply_button.click()
        self.assertEqual(len(manager.history_edit_graph.results[output.id].linked_edges),3)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),before)

    def test_real_manage_lost_projection_accepts_a_compatible_arc_and_rejects_lost_roles(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,stock,source,output,_,key,index = fixture()
        link, _ = make_surface_projection(source.id,graph.results[source.id],key,stock.id,
                                          graph.results[stock.id],index,graph.body_names[stock.id],closest=True)
        graph.edit(output.id,parameters={'entities':[],'links':[link]})
        replacement = Feature.create('Alternative arc','planar_sketch',
                                     planar_data(arc(-.25,1.48)),source.input_id)
        unsuitable = Feature.create('Shorter arc','planar_sketch',
                                    planar_data(arc(.64,1.12)),source.input_id)
        broken = graph.inserting(len(graph.features)-1,[replacement,unsuitable])
        broken = broken.replacing(replace(source,parameters=planar_data(arc(last=1.02))))
        self.assertIn(link['id'],broken.link_issues[output.id])
        manager,_ = viewport.SketchSceneConstraintsTest.viewport(self,output,broken)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self,manager)
        self.addCleanup(viewport.dispose_viewport_test_widget,owner.window)

        def show(panel):
            panel.session=manager.sketch_modifier
            owner.sketch_modifier_panel=panel
            self.addCleanup(viewport.dispose_viewport_test_widget,panel)

        def authorize_source(kind, _title, *, allowed):
            chosen = source_choice[0] if kind=='sketch_curve' else stock.id
            self.assertIn(chosen,allowed)
            return chosen

        owner.show_sketch_modifier_panel=show
        owner.choose_sketch_link_source=authorize_source
        source_choice=[unsuitable.id]
        self.addCleanup(manager.stop_sketch_modifier)
        for compatible in (False,True):
            source_choice[0]=replacement.id if compatible else unsuitable.id
            self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
            session=manager.sketch_modifier
            replacement_key, = session.lines
            with patch.object(session,'_picked_source',return_value=replacement_key), patch.object(session,'_picked_target',return_value=index):
                session.apply()
                session.apply()
            if not compatible:
                self.assertIsNone(session.preview_link)
                self.assertFalse(session.confirm())
                self.assertIn(link['id'],manager.history_edit_graph.link_issues[output.id])
                manager.stop_sketch_modifier()
                continue
            self.assertEqual(len(session.preview),3)
            self.assertEqual(session.preview_link['section_roles'],link['section_roles'])
            self.assertTrue(session.confirm())
        fixed = manager.history_edit_graph
        self.assertNotIn(link['id'],fixed.link_issues.get(output.id,{}))
        repaired, = fixed.feature_step(output.id).parameters['links']
        self.assertEqual(repaired['id'],link['id'])
        self.assertEqual(repaired['source_id'],replacement.id)
        self.assertEqual(len(fixed.results[output.id].linked_edges),3)

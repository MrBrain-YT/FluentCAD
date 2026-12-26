"""Full and trimmed periodic spline intersections remain exact named sketch geometry."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.GeomConvert import GeomConvert

import test_exact_closed_conic_sketch_section as conic_fixture
import test_sketch_periodic_orthographic as spline_fixture
from UI.model.curve_spans import make_curve_edge, native_curve
from UI.model.exact_periodic_spline_line_section import (
    EXACT_PERIODIC_SPLINE_LINE_ARCHIVE, EXACT_PERIODIC_SPLINE_LINE_SECTION, exact_periodic_spline_line_section,
    is_periodic_spline_line_pair,
)
from UI.model.feature_graph import feature_dependencies
from UI.model.nurbs import periodic_nurbs_edge
from UI.model.project_to_surface import group_section_pieces, validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot


POINTS = [(x,y,0.) for x,y,_ in spline_fixture.POINTS]


def line(lo, hi, height=8.):
    return cad.Edge.make_line((lo,2.,height+.5*lo), (hi,2.,height+.5*hi))


def native_periodic(weighted):
    if weighted:
        return periodic_nurbs_edge(POINTS,3,spline_fixture.WEIGHTS,spline_fixture.SPANS)
    return cad.Edge.make_spline(POINTS,periodic=True)


def sketch_fixture(lo=-.5, hi=.5):
    graph, spline, segment, receiver = conic_fixture.linked_fixture(lo,hi)
    points = {str(i):[x,y] for i,(x,y,_) in enumerate(POINTS)}
    graph.edit(spline.id,parameters={'points':points,'entities':[{
        'type':'periodic_nurbs','points':list(points),'degree':3,
        'weights':list(spline_fixture.WEIGHTS),'spans':list(spline_fixture.SPANS),
    }]})
    return graph,spline,segment,receiver


class ExactPeriodicSplineLineSectionTest(unittest.TestCase):
    def assert_trimmed_curve(self, edge, spline, height=8.):
        self.assertEqual(edge.geom_type,cad.GeomType.BSPLINE)
        self.assertTrue(edge.is_valid)
        for t in (0.,.04,.18,.37,.56,.73,.92,1.):
            p = edge.position_at(t)
            self.assertAlmostEqual(p.Z,height+.5*p.X,places=7)
            self.assertLess(cad.Vertex(p.X,p.Y,0.).distance_to(spline),1.e-7)

    def test_native_full_period_keeps_poles_weights_knots_domain_and_original_direction(self):
        for weighted in (False,True):
            source = native_periodic(weighted)
            old,lo,hi = native_curve(source)
            for spline,swapped in ((source,False),(source.reversed(),True)):
                with self.subTest(weighted=weighted,swapped=swapped):
                    segment = line(-14.,14.)
                    self.assertTrue(is_periodic_spline_line_pair(spline,segment))
                    args = (segment,(0,1,0),spline,(0,0,1)) if swapped else (spline,(0,0,1),segment,(0,1,0))
                    (whole,) = exact_periodic_spline_line_section(*args)
                    self.assertTrue(whole.is_closed)
                    self.assertEqual(whole.is_forward,spline.is_forward)
                    mapped,first,last = native_curve(whole)
                    self.assertEqual((mapped.Degree(),mapped.NbPoles(),mapped.NbKnots(),first,last),
                                     (old.Degree(),old.NbPoles(),old.NbKnots(),lo,hi))
                    self.assertTrue(mapped.IsPeriodic())
                    self.assertEqual(mapped.IsRational(),weighted)
                    for i in range(1,old.NbKnots()+1):
                        self.assertEqual((mapped.Knot(i),mapped.Multiplicity(i)),(old.Knot(i),old.Multiplicity(i)))
                    for i in range(1,old.NbPoles()+1):
                        x,y,_ = old.Pole(i).Coord()
                        np.testing.assert_allclose(mapped.Pole(i).Coord(),(x,y,8.+.5*x),atol=1.e-9)
                        self.assertEqual(mapped.Weight(i),old.Weight(i))
                    self.assert_trimmed_curve(whole,source)

    def test_finite_curtain_keeps_two_branches_and_does_not_remove_the_native_seam(self):
        for weighted in (False,True):
            source = native_periodic(weighted)
            projected = exact_periodic_spline_line_section(source,(0,0,1),line(-.5,.5),(0,1,0))
            reversed_edges = exact_periodic_spline_line_section(source.reversed(),(0,0,1),line(-.5,.5),(0,1,0))
            self.assertEqual(len(projected),2 if weighted else 3)
            group = group_section_pieces(projected,cad.Plane.XY)
            self.assertEqual(len(group.topology),2)
            for branch in group.topology:
                self.assertFalse(branch[0])
                self.assertEqual(set(branch[1]),{'BSPLINE'})
            for edge, reverse in zip(projected,reversed(reversed_edges),strict=True):
                self.assertFalse(edge.is_closed)
                self.assert_trimmed_curve(edge,source)
                self.assertEqual(edge.is_forward,not reverse.is_forward)
                for t in (0.,.3,.7,1.):
                    p = edge.position_at(t)
                    self.assertLessEqual(abs(p.X),.5+1.e-7)
                    self.assertLess((p-reverse.position_at(1.-t)).length,1.e-7)

    def test_independent_rigid_pose_preserves_native_world_curve_in_both_source_orders(self):
        spline = native_periodic(True)
        segment = line(-.5,.5)
        pose = cad.Pos(11.,-7.,13.) * cad.Rot(23.,67.,-41.)
        shift = cad.Vertex(0.,0.,0.).moved(pose).center()
        n,m = (cad.Vertex(*axis).moved(pose).center()-shift for axis in ((0.,0.,1.),(0.,1.,0.)))
        baseline = exact_periodic_spline_line_section(spline,(0,0,1),segment,(0,1,0))
        result = exact_periodic_spline_line_section(segment.moved(pose),m,spline.moved(pose),n)
        self.assertEqual(len(result),len(baseline))
        for expected,edge in zip(baseline,result,strict=True):
            self.assertEqual(native_curve(expected)[0].Degree(),native_curve(edge)[0].Degree())
            self.assertEqual(expected.is_forward,edge.is_forward)
            for t in (0.,.21,.41,.81,1.):
                point = cad.Vertex(*expected.position_at(t)).moved(pose).center()
                self.assertLess((edge.position_at(t)-point).length,2.e-7)

    def test_parallel_disjoint_and_tangent_end_curtains_fail_closed(self):
        spline = native_periodic(True)
        with self.assertRaisesRegex(ValueError,'parallel'):
            exact_periodic_spline_line_section(spline,(0,0,1),
                cad.Edge.make_line((1.,2.,-3.),(1.,2.,3.)),(0,1,0))
        with self.assertRaisesRegex(ValueError,'does not cross'):
            exact_periodic_spline_line_section(spline,(0,0,1),line(30.,35.),(0,1,0))
        circle = cad.Edge.make_circle(3.)
        curve,_,_ = native_curve(circle)
        periodic = make_curve_edge(GeomConvert.CurveToBSplineCurve_s(curve))
        self.assertTrue(is_periodic_spline_line_pair(periodic,line(-8.,3.)))
        with self.assertRaisesRegex(ValueError,'tangency'):
            exact_periodic_spline_line_section(periodic,(0,0,1),line(-8.,3.),(0,1,0))

    def test_archive_rebuilds_after_live_edit_and_marks_changed_branch_topology_lost(self):
        graph,spline,segment,receiver = sketch_fixture()
        link,geometry = conic_fixture.linked_recipe(graph,spline,segment)
        self.assertEqual(link['direction_mode'],EXACT_PERIODIC_SPLINE_LINE_SECTION)
        self.assertEqual(link['section_topology'],[{'closed':False,'types':['BSPLINE']}]*2)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        feature = graph.feature_step(receiver.id)
        self.assertEqual(feature_dependencies(feature),{spline.id,segment.id,receiver.input_id})
        names = tuple(name for name,_ in geometry.edges)
        with TemporaryDirectory() as loc:
            path,wrong = Path(loc,'periodic-section.fcad'),Path(loc,'old.fcad')
            save_snapshot(path,None,[],[],feature_graph=graph)
            with ZipFile(path) as source, ZipFile(wrong,'w') as destination:
                manifest = json.loads(source.read('manifest.json'))
                self.assertEqual(manifest['version'],EXACT_PERIODIC_SPLINE_LINE_ARCHIVE)
                for name in source.namelist():
                    destination.writestr(name,json.dumps({**manifest,'version':690}) if name=='manifest.json'
                                         else source.read(name))
            with self.assertRaisesRegex(ValueError,'projection archive'):
                load_snapshot(wrong)
            replay = load_snapshot(path,include_feature_graph=True)[-1]
        receiver_result = replay.results[receiver.id]
        self.assertEqual(tuple(name for name,_ in receiver_result.linked_edges),names)
        before = replay.feature_step(segment.id)
        replay.edit(segment.id,parameters={**before.parameters,'points':{'a':[-.5,8.75],'b':[.5,9.25]}})
        self.assertFalse(lost_projections(replay,receiver.id))
        self.assertEqual(tuple(name for name,_ in replay.results[receiver.id].linked_edges),names)
        for _,edge in replay.results[receiver.id].linked_edges:
            self.assert_trimmed_curve(edge,native_periodic(True),height=9.)
        replay.edit(segment.id,parameters={**before.parameters,'points':{'a':[-14.,1.],'b':[14.,15.]}})
        stale, = lost_projections(replay,receiver.id)
        self.assertEqual(stale.identifier,link['id'])
        self.assertEqual(set(replay.results[receiver.id].unresolved_section_curves),set(names))
        replay.edit(segment.id,parameters=before.parameters)
        self.assertFalse(lost_projections(replay,receiver.id))
        same,review = conic_fixture.linked_recipe(replay,spline,segment,link_id=link['id'],
                                                  preserve_exact_mode=EXACT_PERIODIC_SPLINE_LINE_SECTION)
        self.assertEqual(same,link)
        self.assertEqual(tuple(name for name,_ in review.edges),names)

    def test_mode_will_not_relabel_open_or_mixed_type_topology_as_periodic(self):
        graph,spline,segment,_ = sketch_fixture(-14.,14.)
        link,geometry = conic_fixture.linked_recipe(graph,spline,segment)
        self.assertEqual(link['section_topology'],[{'closed':True,'types':['BSPLINE']}])
        self.assertTrue(geometry.edges[0][1].is_closed)
        for fake in ([{'closed':True,'types':['LINE']}], [{'closed':True,'types':['BSPLINE']},
                                                        {'closed':False,'types':['BSPLINE']}],
                     [{'closed':False,'types':['BEZIER','BSPLINE'] }]):
            with self.subTest(fake=fake), self.assertRaises(ValueError):
                validate_surface_projection({**link,'section_topology':fake})

    def test_native_exact_review_commits_periodic_trim_in_one_undo(self):
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.sketch_intersection_review import SketchIntersectionReview
        from UI.main.shell_language import ShellLanguage
        import test_sketch_scene_constraints as viewport_fixture
        import test_zz_sketch_intersection_groups as section_fixture

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,spline,segment,receiver = sketch_fixture()
        manager,_ = viewport_fixture.SketchSceneConstraintsTest.viewport(self,receiver,graph)
        owner,errors = section_fixture.SectionReviewControlsTest.owner(self,manager)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        section_fixture.SectionReviewControlsTest.choose(self,owner,spline,segment,second_title='Выберите второй эскиз')
        self.assertTrue(owner.start_sketch_surface_projection(sketch_pair=True))
        panel = owner.sketch_modifier_panel
        exact = panel.findChild(QtWidgets.QCheckBox,'sketchIntersectionExactAffine')
        self.assertEqual(exact.text(),'Точное пересечение эскизов')
        exact.setChecked(True)
        session = manager.sketch_modifier
        session._picked_source = lambda:next(iter(session.lines))
        session._picked_target = lambda:next(iter(session.target_actors.values()))
        manager._on_click()
        manager._on_click()
        self.assertEqual(session.preview_link['direction_mode'],EXACT_PERIODIC_SPLINE_LINE_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.accessibleName(),'Кривые пересечения')
        self.assertEqual(review.rows.topLevelItemCount(),2)
        self.assertEqual(graph.results[receiver.id].linked_edges,())
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        applied = manager.history_edit_graph.results[receiver.id]
        self.assertEqual([edge.geom_type for _,edge in applied.linked_edges],[cad.GeomType.BSPLINE]*2)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.results[receiver.id].linked_edges,())

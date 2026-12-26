"""Finite line rails on a native spline period, including its exact seam."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.GeomConvert import GeomConvert

import test_exact_closed_conic_sketch_section as conic_fixture
import test_exact_periodic_spline_line_section as periodic_fixture
from UI.model.curve_spans import make_curve_edge, native_curve
from UI.model.exact_periodic_spline_line_section import (
    EXACT_PERIODIC_SPLINE_LINE_SECTION, EXACT_PERIODIC_SPLINE_RAIL_ARCHIVE, EXACT_PERIODIC_SPLINE_RAIL_SECTION,
    exact_periodic_spline_line_mode, exact_periodic_spline_rail_section,
)
from UI.model.feature_graph import feature_dependencies
from UI.model.project_to_surface import named_surface_projection_curves, validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot


def rail_line(x, trailing=False):
    line = cad.Edge.make_line((x,2.,-3.),(x,2.,7.))
    return line.reversed() if trailing else line


def rail_fixture():
    graph,spline,segment,receiver = periodic_fixture.sketch_fixture()
    (_,edge), = named_surface_projection_curves(graph.results[spline.id])
    x = edge.position_at(0.).X
    graph.edit(segment.id,parameters={'points':{'a':[x,-3.],'b':[x,7.]},
                                      'entities':[{'type':'line','points':['a','b']}]})
    return graph,spline,segment,receiver,x


class ExactPeriodicSplineRailSectionTest(unittest.TestCase):
    def assert_rails(self, result, spline, x, *, reversed_line=False):
        for edge in result:
            self.assertTrue(edge.is_valid)
            self.assertEqual(edge.geom_type,cad.GeomType.LINE)
            self.assertAlmostEqual(edge.length,10.,places=7)
            expected = (7.,-3.) if reversed_line else (-3.,7.)
            self.assertEqual(tuple(round(edge.position_at(t).Z,7) for t in (0.,1.)),expected)
            for t in (0.,.2,.7,1.):
                p = edge.position_at(t)
                self.assertAlmostEqual(p.X,x,places=7)
                self.assertLess(cad.Vertex(x,p.Y,0.).distance_to(spline),1.e-7)

    def test_exact_native_seam_is_counted_once_in_both_source_directions_and_orders(self):
        for weighted in (False,True):
            source = periodic_fixture.native_periodic(weighted)
            seam = source.position_at(0.)
            for spline,reverse_line in ((source,False),(source.reversed(),True)):
                with self.subTest(weighted=weighted,reversed=reverse_line):
                    segment = rail_line(seam.X,reverse_line)
                    args = ((spline,(0,0,1),segment,(0,1,0)) if spline.is_forward
                            else (segment,(0,1,0),spline,(0,0,1)))
                    self.assertEqual(exact_periodic_spline_line_mode(*args),EXACT_PERIODIC_SPLINE_RAIL_SECTION)
                    result = exact_periodic_spline_rail_section(*args)
                    self.assertEqual(len(result),2)
                    self.assertEqual(sum(abs(edge.position_at(.3).Y-seam.Y)<1.e-7 for edge in result),1)
                    self.assertGreater(abs(result[0].position_at(.3).Y-result[1].position_at(.3).Y),2.)
                    self.assert_rails(result,source,seam.X,reversed_line=reverse_line)

    def test_rigid_pose_preserves_separate_lines_and_authored_endpoint_orientation(self):
        spline = periodic_fixture.native_periodic(True)
        x = spline.position_at(0.).X+.6
        segment = rail_line(x,True)
        source = exact_periodic_spline_rail_section(spline,(0,0,1),segment,(0,1,0))
        pose = cad.Pos(12.,-8.,6.) * cad.Rot(22.,44.,-31.)
        shift = cad.Vertex(0.,0.,0.).moved(pose).center()
        n,m = (cad.Vertex(*axis).moved(pose).center()-shift for axis in ((0.,0.,1.),(0.,1.,0.)))
        rotated = exact_periodic_spline_rail_section(spline.moved(pose),n,segment.moved(pose),m)
        self.assertEqual(len(rotated),2)
        for actual, expected in zip(rotated,source,strict=True):
            for t in (0.,.3,.8,1.):
                point = cad.Vertex(*expected.position_at(t)).moved(pose).center()
                self.assertLess((actual.position_at(t)-point).length,1.e-7)

    def test_four_transverse_roots_are_not_simplified_to_an_outermost_pair(self):
        source = cad.Edge.make_spline([(-4,-5,0),(4,-5,0),(4,-2,0),(-2,-2,0),
                                      (-2,2,0),(4,2,0),(4,5,0),(-4,5,0)],periodic=True)
        result = exact_periodic_spline_rail_section(source,(0,0,1),rail_line(0.),(0,1,0))
        self.assertEqual(len(result),4)
        offsets = sorted(edge.position_at(.3).Y for edge in result)
        self.assertTrue(offsets[0]<offsets[1]<0.<offsets[2]<offsets[3])
        self.assert_rails(result,source,0.)

    def test_tangent_seam_disjoint_plane_and_transverse_mode_are_not_relabelled(self):
        circle = cad.Edge.make_circle(3.)
        curve,_,_ = native_curve(circle)
        spline = make_curve_edge(GeomConvert.CurveToBSplineCurve_s(curve))
        self.assertAlmostEqual(spline.position_at(0.).X,3.)
        with self.assertRaisesRegex(ValueError,'without tangency'):
            exact_periodic_spline_rail_section(spline,(0,0,1),rail_line(3.),(0,1,0))
        with self.assertRaisesRegex(ValueError,'does not meet'):
            exact_periodic_spline_rail_section(spline,(0,0,1),rail_line(15.),(0,1,0))
        generic_line = periodic_fixture.line(-1.,1.)
        self.assertEqual(exact_periodic_spline_line_mode(spline,(0,0,1),generic_line,(0,1,0)),
                         EXACT_PERIODIC_SPLINE_LINE_SECTION)
        with self.assertRaisesRegex(ValueError,'no longer define parallel'):
            exact_periodic_spline_rail_section(spline,(0,0,1),generic_line,(0,1,0))

    def test_archive_relinks_at_and_beyond_seam_and_rejects_wrong_mode_or_odd_branch_count(self):
        graph,spline,segment,receiver,x = rail_fixture()
        link,preview = conic_fixture.linked_recipe(graph,spline,segment)
        self.assertEqual(link['direction_mode'],EXACT_PERIODIC_SPLINE_RAIL_SECTION)
        self.assertEqual(link['section_topology'],[{'closed':False,'types':['LINE']}]*2)
        with self.assertRaisesRegex(ValueError,'separate pairs'):
            validate_surface_projection({**link,'section_topology':[{'closed':False,'types':['LINE']}]})
        names = tuple(name for name,_ in preview.edges)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        feature = graph.feature_step(receiver.id)
        self.assertEqual(feature_dependencies(feature),{spline.id,segment.id,receiver.input_id})
        with TemporaryDirectory() as loc:
            path,wrong = Path(loc,'periodic-rails.fcad'),Path(loc,'old.fcad')
            save_snapshot(path,None,[],[],feature_graph=graph)
            with ZipFile(path) as source, ZipFile(wrong,'w') as destination:
                manifest = json.loads(source.read('manifest.json'))
                self.assertEqual(manifest['version'],EXACT_PERIODIC_SPLINE_RAIL_ARCHIVE)
                for name in source.namelist():
                    destination.writestr(name,json.dumps({**manifest,'version':691}) if name=='manifest.json'
                                         else source.read(name))
            with self.assertRaisesRegex(ValueError,'projection archive'):
                load_snapshot(wrong)
            replay = load_snapshot(path,include_feature_graph=True)[-1]
        before = replay.feature_step(segment.id)
        replay.edit(segment.id,parameters={**before.parameters,'points':{'a':[x+.6,-3.],'b':[x+.6,7.]}})
        updated = replay.results[receiver.id].linked_edges
        self.assertEqual(tuple(name for name,_ in updated),names)
        self.assertFalse(lost_projections(replay,receiver.id))
        self.assert_rails([edge for _,edge in updated],periodic_fixture.native_periodic(True),x+.6)
        replay.edit(segment.id,parameters={**before.parameters,'points':{'a':[x-.5,3.],'b':[x+.5,4.]}})
        missing, = lost_projections(replay,receiver.id)
        self.assertEqual(missing.identifier,link['id'])
        self.assertEqual(set(replay.results[receiver.id].unresolved_section_curves),set(names))
        with self.assertRaisesRegex(ValueError,'no longer define parallel'):
            conic_fixture.linked_recipe(replay,spline,segment,link_id=link['id'],
                                         preserve_exact_mode=EXACT_PERIODIC_SPLINE_RAIL_SECTION)
        replay.edit(segment.id,parameters=before.parameters)
        self.assertFalse(lost_projections(replay,receiver.id))
        restored,preview2 = conic_fixture.linked_recipe(replay,spline,segment,link_id=link['id'],
                                                        preserve_exact_mode=EXACT_PERIODIC_SPLINE_RAIL_SECTION)
        self.assertEqual(restored,link)
        self.assertEqual(tuple(name for name,_ in preview2.edges),names)

    def test_native_russian_review_commits_two_rails_and_undoes_once(self):
        from PySide6 import QtCore, QtTest, QtWidgets
        from UI.main.shell_language import ShellLanguage
        from UI.main.sketch_intersection_review import SketchIntersectionReview
        import test_sketch_scene_constraints as viewport_fixture
        import test_zz_sketch_intersection_groups as section_fixture

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,spline,segment,receiver,x = rail_fixture()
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
        self.assertEqual(session.preview_link['direction_mode'],EXACT_PERIODIC_SPLINE_RAIL_SECTION)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.accessibleName(),'Кривые пересечения')
        self.assertEqual(review.rows.topLevelItemCount(),2)
        self.assertFalse(graph.results[receiver.id].linked_edges)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        applied = manager.history_edit_graph.results[receiver.id].linked_edges
        self.assert_rails([edge for _,edge in applied],periodic_fixture.native_periodic(True),x)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertFalse(manager.history_edit_graph.results[receiver.id].linked_edges)

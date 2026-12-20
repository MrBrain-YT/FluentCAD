"""Regression cases for safe inferred constraints, previews and one-action history."""

import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets
from shiboken6 import isValid

from UI.main.operation_panel import OperationPanel
from UI.main.sketch_relation_review_panel import SketchRelationReviewPanel, proposal_label
from UI.model.constraints import Constraint, solve_constraints
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.sketch_relation_proposals import (
    ANGLES_AND_GAPS, CATEGORY_ORDER, CENTER, DATUM, DIMENSION, DIRECTION, EQUALITY, GEOMETRIC_FAMILIES, SYMMETRY, TOUCH,
    MAX_PER_FAMILY, Proposal, contact_still_finite, propose_relations, review_curve,
)
from UI.model.sketch_relation_review import (
    CONFLICT, EXISTS, LOST, NO_FREEDOM, NOT_FINITE, READY, TRAVEL, UNRELATED,
    _matches_drawn_curve, collect_review_selection, protected_shared_points, prove_relations,
)
from UI.model.snapshot import load_snapshot, save_snapshot

import test_fusion_fillet_flow as flow_fixture
from test_sketch_scene_constraints import dispose_viewport_test_widget


def line(a,b,**options):
    return {'type':'line','points':[a,b],**options}


def circle(center,radius,**options):
    return {'type':'circle','center':center,'radius':radius,**options}


def arc(a,b,m):
    return {'type':'arc','points':[a,b,m]}


def fixed(name,value):
    return {'kind':'fixed','entities':[name],'value':list(value)}


def sketch_graph(points,entities,constraints=(),*,prefix=()):
    plane = Feature.create('Plane','datum_plane',{})
    sketch = Feature.create('Sketch','planar_sketch',{'points':points,'entities':entities,
                                                     'constraints':list(constraints)},plane.id)
    return FeatureGraph([*prefix,plane,sketch]),sketch.id


def state_of(g,s):
    return g.results[s].constraint_status


def curves_of(g,s,indices=None):
    entities = g.feature_step(s).parameters['entities']
    if indices is None:
        indices = range(len(entities))
    return tuple(review_curve(entities,i,0) for i in indices)


def kinds(proposals):
    return [p.kind for p in proposals]


def options_for(graph,s,points=(),*,families=GEOMETRIC_FAMILIES,indices=None,**kwargs):
    return propose_relations(state_of(graph,s),curves_of(graph,s,indices),points,families=families,**kwargs)


def native_fixture():
    return sketch_graph({'a':[0.,0.],'b':[5.,.04],'c':[5.015,0.],'d':[9.,0.],
                         'mid':[2.5,.008],'q':[3.,-4.],'free':[8.,7.]},
                        [line('a','b'),line('c','d'),circle('q',3.96)])


class RelationDiscoveryTest(unittest.TestCase):
    def test_selected_near_endpoints_and_midpoint_are_ranked_not_applied(self):
        graph,s = native_fixture()
        original = graph.to_data()
        choices = options_for(graph,s,['mid'],families=(TOUCH,),indices=(0,1))
        self.assertEqual(set(kinds(choices)),{'coincident','midpoint'})
        pair = next(p for p in choices if p.kind=='coincident')
        midpoint = next(p for p in choices if p.kind=='midpoint')
        self.assertEqual(pair.operands,('b','c'))
        self.assertEqual(midpoint.operands,('mid',('a','b')))
        reversed_items = propose_relations(state_of(graph,s),list(reversed(curves_of(graph,s,(0,1)))),
                                           ['mid','mid'],families=(TOUCH,))
        self.assertEqual(choices,reversed_items)
        self.assertEqual(graph.to_data(),original)

    def test_three_plausible_endpoint_mates_and_same_native_polyline_are_not_guessed(self):
        g,s = sketch_graph({'a':[0.,0.],'b':[2.,0.],'c':[2.02,.01],'d':[4.,1.],
                            'e':[2.01,-.02],'f':[4.,-1.]},[line('a','b'),line('c','d'),line('e','f')])
        self.assertNotIn('coincident',kinds(options_for(g,s,families=(TOUCH,))))
        entities = [{'type':'line','points':['a','b','c','d']}]
        spans = [review_curve(entities,0,i) for i in range(3)]
        selected = propose_relations(state_of(g,s),spans,[],families=(TOUCH,))
        self.assertNotIn('coincident',kinds(selected))

    def test_line_and_round_sliding_points_require_finite_or_unique_support(self):
        g,s = sketch_graph({'a':[0.,0.],'b':[6.,0.],'p':[1.6,.01],'x':[6.1,.01],
                            'c':[15.,0.],'q':[17.01,0.],'r':[20.,0.]},[line('a','b'),circle('c',2.)])
        proposals = options_for(g,s,['p','x','q','r'],families=(TOUCH,))
        self.assertIn(('p',('a','b')),[p.operands for p in proposals if p.kind=='point_on_line'])
        self.assertIn(('q',('c','@circle:1')),[p.operands for p in proposals if p.kind=='point_on_circle'])
        self.assertFalse(any(set(p.points)&{'x','r'} for p in proposals))

    def test_hidden_arc_side_is_not_used_for_sliding_contact(self):
        g,s = sketch_graph({'a':[-2.,0.],'b':[2.,0.],'m':[0.,2.],
                            'up':[.02,2.01],'down':[.02,-2.01]},[arc('a','b','m')])
        choices = options_for(g,s,['up','down'],families=(TOUCH,))
        sliding = [p for p in choices if p.kind=='point_on_arc']
        self.assertEqual([p.points for p in sliding],[('up',)])

    def test_finite_line_circle_tangency_rejects_the_extension(self):
        points = {'a':[-3.,0.],'b':[3.,0.],'near':[0.,2.02],'outside':[5.,2.01]}
        graph,s = sketch_graph(points,[line('a','b'),circle('near',2.),circle('outside',2.)])
        tangencies = [p for p in options_for(graph,s,families=(TOUCH,)) if p.kind=='tangent_line_circle']
        self.assertEqual(len(tangencies),1)
        self.assertEqual(tangencies[0].curves[-1].refs[0],'near')

    def test_round_tangency_keeps_external_and_internal_branches_distinct(self):
        graph,s = sketch_graph({'a':[0.,0.],'b':[4.02,0.],'c':[15.,0.],'d':[17.02,0.]},
                               [circle('a',2.),circle('b',2.),circle('c',3.),circle('d',1.)])
        contact = options_for(graph,s,families=(TOUCH,))
        self.assertEqual(set(kinds(contact)),{'tangent_circles_external','tangent_circles_internal'})
        outcome = prove_relations(graph,s,contact)
        self.assertEqual(set(kinds(outcome.accepted)),set(kinds(contact)))
        solved = state_of(outcome.graph,s)
        a,b,c,d = [solved.points[name] for name in 'abcd']
        ra,rb,rc,rd = [solved.radii[f'@circle:{i}'] for i in range(4)]
        self.assertAlmostEqual(np.linalg.norm(a-b),ra+rb,places=6)
        self.assertAlmostEqual(np.linalg.norm(c-d),abs(rc-rd),places=6)

    def test_full_line_roles_and_equal_radius_mixed_arc_circle(self):
        points = {'a':[0.,0.],'b':[2.,2.],'c':[3.,3.02],'d':[5.,5.02],
                  'e':[10.,10.],'f':[12.,8.],'r':[21.,0.],
                  'p':[30.,0.],'q':[34.,0.],'m':[32.,2.]}
        graph,s = sketch_graph(points,[line('a','b'),line('c','d'),line('e','f'),circle('r',2.),arc('p','q','m')])
        proposed = options_for(graph,s,families=(DIRECTION,EQUALITY))
        self.assertTrue({'collinear','perpendicular','equal_length','equal_radius_arc_circle'} <= set(kinds(proposed)))
        result = prove_relations(graph,s,proposed)
        self.assertIn('equal_radius_arc_circle',kinds(result.accepted))
        self.assertIn('collinear',kinds(result.accepted))
        self.assertIn('perpendicular',kinds(result.accepted))

    def test_equal_closed_circle_duplicates_skipped_but_concentric_pair_keeps_radii(self):
        g,s = sketch_graph({'a':[0.,0.],'b':[.015,0.]},[circle('a',2.),circle('b',2.01)])
        self.assertEqual(options_for(g,s,families=(CENTER,EQUALITY)),())
        g,s = sketch_graph({'a':[0.,0.],'b':[.015,0.]},[circle('a',2.),circle('b',4.)])
        proposed = options_for(g,s,families=(CENTER,EQUALITY))
        self.assertEqual(kinds(proposed),['concentric'])
        result = prove_relations(g,s,proposed)
        self.assertEqual(len(result.accepted),1)
        state = state_of(result.graph,s)
        np.testing.assert_allclose(state.points['a'],state.points['b'],atol=1.e-8)
        self.assertEqual(state.radii,{'@circle:0':2.,'@circle:1':4.})

    def test_origin_and_two_nonconnected_points_only_when_explicit_and_unambiguous(self):
        points = {'at':[.01,0.],'p':[1.,2.],'q':[4.,2.01],'r':[7.,2.015],'z':[2.,6.]}
        graph,s = sketch_graph(points,[line('p','z')])
        only = options_for(graph,s,['at','p','q'],families=(TOUCH,DIRECTION))
        self.assertIn('coincident_origin',kinds(only))
        self.assertIn((('p','q'),),[p.operands for p in only if p.kind=='horizontal'])
        crowded = options_for(graph,s,['at','p','q','r'],families=(DIRECTION,))
        self.assertFalse(any(p.points for p in crowded))
        report = prove_relations(graph,s,only)
        self.assertIn('coincident_origin',kinds(report.accepted))
        np.testing.assert_allclose(state_of(report.graph,s).points['at'],[0.,0.],atol=1.e-7)

    def test_symmetry_requires_explicit_axis_and_matches_reversed_segment(self):
        points = {'axis_a':[0.,-5.],'axis_b':[0.,10.],
                  'p':[-2.01,1.],'q':[2.,1.02],
                  'l_a':[-3.,3.],'l_b':[-5.,4.],'r_a':[5.01,4.],'r_b':[3.,3.],
                  'c_a':[-3.,8.],'c_b':[3.01,8.]}
        g,s = sketch_graph(points,[line('axis_a','axis_b',construction=True),line('l_a','l_b'),
                                   line('r_a','r_b'),circle('c_a',1.),circle('c_b',1.01)],
                           [fixed(n,points[n]) for n in ('axis_a','axis_b')])
        self.assertEqual(options_for(g,s,['p','q'],families=(SYMMETRY,)),())
        axis = curves_of(g,s)[0]
        reflection = options_for(g,s,['p','q'],families=(SYMMETRY,),axis=axis)
        self.assertEqual(set(kinds(reflection)),{'symmetric','symmetric_line','symmetric_circle'})
        line_pick = next(p for p in reflection if p.kind=='symmetric_line')
        self.assertEqual(line_pick.operands[1],('r_b','r_a'))
        result = prove_relations(g,s,reflection)
        self.assertEqual(len(result.accepted),3)
        after = state_of(result.graph,s)
        for a,b in [('p','q'),('l_a','r_b'),('l_b','r_a'),('c_a','c_b')]:
            np.testing.assert_allclose(after.points[a]*[-1.,1.],after.points[b],atol=1.e-7)
        np.testing.assert_allclose(after.points['axis_a'],points['axis_a'],atol=1.e-12)
        np.testing.assert_allclose(after.points['axis_b'],points['axis_b'],atol=1.e-12)


    def test_family_limits_deterministic_without_exhausting_pair_budget(self):
        points = {f'p{i}':[float(i*5),float(i%2)*2] for i in range(32)}
        entries = [line(f'p{i}',f'p{i+1}') for i in range(0,32,2)]
        g,s = sketch_graph(points,entries)
        batch = options_for(g,s,families=(DIRECTION,DIMENSION,EQUALITY))
        for group in CATEGORY_ORDER:
            self.assertLessEqual(len([p for p in batch if p.category==group]),MAX_PER_FAMILY)
        self.assertEqual(len([p for p in batch if p.category==DIMENSION]),MAX_PER_FAMILY)
        self.assertEqual(batch,propose_relations(state_of(g,s),reversed(curves_of(g,s)),[],
                                                families=(DIRECTION,DIMENSION,EQUALITY)))

    def test_rejects_invalid_tolerances_unknown_datum_and_non_native_curve_span(self):
        g,s = native_fixture()
        with self.assertRaisesRegex(ValueError,'tolerances'):
            options_for(g,s,distance=.7)
        with self.assertRaisesRegex(ValueError,'datum'):
            options_for(g,s,families=(DATUM,),datum='unknown')
        self.assertIsNone(review_curve([circle('c',2.,curve_spans=[[0.,90.]])],0,0))
        self.assertIsNone(review_curve([line('a','b')],0,1))
        self.assertIsNone(review_curve([{'type':'ellipse','center':'c','major_radius':4,'minor_radius':2}],0,0))


class RelationProofTest(unittest.TestCase):
    def test_rank_reduction_and_round_trip_without_unrelated_drift(self):
        graph,s = native_fixture()
        original = graph.to_data()
        proposals = options_for(graph,s,['mid'],families=(TOUCH,DIRECTION),indices=(0,1))
        report = prove_relations(graph,s,proposals)
        self.assertEqual(set(kinds(report.accepted)),{'coincident','midpoint','horizontal'})
        self.assertEqual(report.remaining_before-report.remaining_after,6)
        self.assertEqual([d.status for d in report.decisions].count(READY),4)
        after = state_of(report.graph,s)
        before = state_of(graph,s)
        for name in ('free','q'):
            np.testing.assert_array_equal(after.points[name],before.points[name])
        self.assertEqual(before.radii,after.radii)
        reopened = FeatureGraph.from_data(report.graph.to_data())
        self.assertEqual(state_of(reopened,s).degrees_of_freedom,after.degrees_of_freedom)
        follow = prove_relations(report.graph,s,proposals)
        self.assertIs(follow.graph,report.graph)
        self.assertTrue(all(d.status==EXISTS for d in follow.decisions))
        self.assertEqual(graph.to_data(),original)

    def test_conflict_and_redundant_candidates_report_separately(self):
        pts = {'a':[0.,0.],'b':[10.,.02],'c':[0.,5.],'d':[10.,5.]}
        g,s = sketch_graph(pts,[line('a','b'),line('c','d')],
                           [fixed(n,pts[n]) for n in ('a','b','c','d')])
        report = prove_relations(g,s,options_for(g,s,families=(DIRECTION,)))
        result_by_segment = {d.proposal.operands:d.status for d in report.decisions}
        self.assertEqual(result_by_segment[(('a','b'),)],CONFLICT)
        self.assertEqual(result_by_segment[(('c','d'),)],NO_FREEDOM)
        self.assertIs(report.graph,g)

    def test_bounded_travel_and_outside_link_do_not_survive_review(self):
        points = {'a':[0.,.04],'b':[6.,0.],'linked':[6.,0.],'free':[10.,7.]}
        entries = [line('a','b')]
        g,s = sketch_graph(points,entries,[fixed('a',points['a']),
                                           {'kind':'coincident','entities':['b','linked']}])
        line_pick = options_for(g,s,families=(DIRECTION,))
        self.assertEqual(prove_relations(g,s,line_pick).decisions[0].status,UNRELATED)
        g,s = sketch_graph(points,entries,[fixed('a',points['a'])])
        strict = prove_relations(g,s,options_for(g,s,families=(DIRECTION,)),distance=.005)
        self.assertEqual(strict.decisions[0].status,TRAVEL)
        relaxed = prove_relations(g,s,options_for(g,s,families=(DIRECTION,)),distance=.05)
        self.assertEqual(kinds(relaxed.accepted),['horizontal'])
        np.testing.assert_array_equal(state_of(relaxed.graph,s).points['free'],points['free'])

    def test_unselected_curve_sharing_an_endpoint_is_protected_until_point_is_explicit(self):
        points = {'a':[0.,.04],'b':[4.,0.],'c':[4.,4.]}
        entries = [line('a','b'),line('b','c')]
        g,s = sketch_graph(points,entries,[fixed('a',points['a'])])
        pick = options_for(g,s,families=(DIRECTION,),indices=(0,))
        locked = protected_shared_points(entries,curves_of(g,s,(0,)))
        self.assertEqual(locked,{'b'})
        rejected = prove_relations(g,s,pick,locked_points=locked)
        self.assertEqual(rejected.decisions[0].status,UNRELATED)
        allowed = protected_shared_points(entries,curves_of(g,s,(0,)),explicit=['b'])
        self.assertEqual(kinds(prove_relations(g,s,pick,locked_points=allowed).accepted),['horizontal'])


    def test_existing_linked_dependents_cannot_be_broken_by_preview(self):
        g,s = native_fixture()
        candidates = options_for(g,s,families=(DIRECTION,))
        original = g.to_data()
        with patch.object(g,'replacing',side_effect=RebuildError('dependent broke',feature_id='extrusion')):
            result = prove_relations(g,s,candidates)
        self.assertTrue(result.decisions)
        self.assertTrue(all(x.status==LOST for x in result.decisions))
        self.assertIs(result.graph,g)
        self.assertEqual(g.to_data(),original)

    def test_recognizes_escape_from_short_line_after_solving(self):
        g,s = sketch_graph({'a':[-3.,0.],'b':[3.,0.],'c':[0.,2.]},[line('a','b'),circle('c',2.)])
        proposal = next(p for p in options_for(g,s,families=(TOUCH,)) if p.kind=='tangent_line_circle')
        state = state_of(g,s)
        self.assertTrue(contact_still_finite(proposal,state))
        from dataclasses import replace
        altered = replace(state,points={**state.points,'a':np.array([.5,0.])})
        self.assertFalse(contact_still_finite(proposal,altered))
        with patch('UI.model.sketch_relation_review.contact_still_finite',return_value=False):
            report = prove_relations(g,s,(proposal,))
        self.assertEqual(report.decisions[0].status,NOT_FINITE)


class DimensionReviewTest(unittest.TestCase):
    def test_measured_length_diameter_and_arc_radius_store_real_driving_dimensions(self):
        pts = {'a':[0.,0.],'b':[8.,0.],'c':[14.,0.],'p':[20.,0.],'q':[24.,0.],'m':[22.,2.]}
        g,s = sketch_graph(pts,[line('a','b'),circle('c',2.),arc('p','q','m')])
        proposed = options_for(g,s,families=(DIMENSION,))
        self.assertEqual({p.kind:p.value for p in proposed},{'distance':8.,'diameter':4.,'arc_radius':2.})
        result = prove_relations(g,s,proposed)
        self.assertEqual(len(result.accepted),3)
        self.assertEqual(result.remaining_before-result.remaining_after,3)
        for name in pts:
            np.testing.assert_allclose(state_of(result.graph,s).points[name],pts[name],atol=1.e-7)
        with TemporaryDirectory() as root:
            file = Path(root)/'review.fcad'
            save_snapshot(file,None,[],[],feature_graph=result.graph)
            loaded = load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(s).parameters,result.graph.feature_step(s).parameters)

    def test_anchor_from_selected_circle_center_and_signed_axes_without_motion(self):
        points = {'origin':[4.,5.],'a':[1.,2.],'b':[8.,9.],'other':[-1.,8.]}
        g,s = sketch_graph(points,[circle('origin',2.),line('a','b')])
        from_datum = options_for(g,s,(),families=(DATUM,),datum='origin')
        self.assertEqual({(p.kind,p.points[1]):p.value for p in from_datum},
                         {('horizontal_distance','a'):-3.,('vertical_distance','a'):-3.,
                          ('horizontal_distance','b'):4.,('vertical_distance','b'):4.})
        result = prove_relations(g,s,from_datum)
        self.assertEqual(len(result.accepted),4)
        for name in points:
            np.testing.assert_allclose(state_of(result.graph,s).points[name],points[name],atol=1.e-7)

    def test_signed_angles_round_sweeps_and_projected_gaps_keep_the_pose(self):
        points = {'a':[0.,0.],'b':[5.,0.],'c':[0.,3.],'d':[5.,3.],'e':[10.,0.],'f':[12.,2.],
                  'p':[2.,6.],'q':[24.,0.],'r':[28.,0.],'m':[26.,2.],'x':[35.,0.]}
        g,s = sketch_graph(points,[line('a','b'),line('c','d'),line('e','f'),
                                   arc('q','r','m'),circle('x',2.),circle('x',4.)])
        measured = options_for(g,s,['p'],families=(ANGLES_AND_GAPS,))
        self.assertTrue({'angle','parallel_line_distance','point_line_distance','arc_sweep','radial_gap'} <= set(kinds(measured)))
        check = prove_relations(g,s,measured)
        self.assertTrue({'angle','point_line_distance','arc_sweep','radial_gap'} <= set(kinds(check.accepted)))
        self.assertAlmostEqual(next(p.value for p in measured if p.kind=='radial_gap'),2.)
        for name,value in points.items():
            np.testing.assert_allclose(state_of(check.graph,s).points[name],value,atol=1.e-7)


    def test_combined_measured_size_does_not_pull_preceding_snap_back(self):
        g,s = native_fixture()
        choices = options_for(g,s,['mid'],families=(TOUCH,DIRECTION,DIMENSION))
        result = prove_relations(g,s,choices)
        self.assertTrue(any(d.proposal.category==DIMENSION and d.status==TRAVEL for d in result.decisions))
        state = state_of(result.graph,s)
        self.assertAlmostEqual(state.points['a'][1],state.points['b'][1])
        self.assertAlmostEqual(state.radii['@circle:2'],3.96)


class RelationReviewViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)
        owner = self.owner
        old = owner.operation_panel
        host = owner.render_container
        widget = OperationPanel(host)
        layout = QtWidgets.QVBoxLayout(widget)
        layout.addWidget(owner.operation_title)
        layout.addWidget(owner.operation_scroll)
        footer = QtWidgets.QFrame(widget)
        QtWidgets.QVBoxLayout(footer)
        layout.addWidget(footer)
        footer.hide()
        widget.title,widget.content,widget.scroll = owner.operation_title,owner.operation_content,owner.operation_scroll
        widget.footer = footer
        owner.operation_title.setCheckable(True)
        owner.operation_title.setChecked(True)
        owner.operation_panel = widget
        host.layout().removeWidget(old)
        old.hide()
        widget.hide()
        owner.action_manager.sketch_activity_callback = owner.update_tool_state

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def drop_panel(self,panel):
        if isValid(panel) and getattr(self.owner,'sketch_modifier_panel',None) is panel:
            self.owner.stop_sketch_modifier()
        dispose_viewport_test_widget(panel)

    def viewport(self,graph,s):
        manager = self.owner.action_manager
        manager.start_history_sketch(s,draft_graph=graph)
        manager.plotter.view_xy()
        manager.plotter.enable_parallel_projection()
        manager.plotter.camera.parallel_scale = 15
        return manager

    def open(self,*,datum=False):
        self.assertTrue(self.owner.start_sketch_relation_review(datum=datum))
        panel = self.owner.sketch_modifier_panel
        self.addCleanup(self.drop_panel,panel)
        self.assertIsInstance(panel,SketchRelationReviewPanel)
        self.assertTrue(panel.property('anchorUnderCube'))
        self.assertTrue(panel.session.current())
        return panel

    def test_checkboxes_apply_one_undo_redo_and_do_not_commit_on_scene_click(self):
        graph,s = native_fixture()
        m = self.viewport(graph,s)
        m.set_history_selection([('entity',0),('entity',1),('point','mid')])
        panel = self.open()
        session = panel.session
        original = graph.to_data()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertIn('Degrees of freedom',panel.message.text())
        self.assertFalse(session.apply())
        self.assertEqual(m.history_edit_graph.to_data(),original)
        self.assertTrue(session.preview)
        self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
        for item,proposal in panel.items.values():
            item.setCheckState(0,QtCore.Qt.Checked if proposal.kind=='coincident' else QtCore.Qt.Unchecked)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertFalse(panel.confirm())
        panel.timer.stop()
        panel._review()
        self.assertEqual(kinds(session.accepted),['coincident'])
        panel.show_preview.setChecked(False)
        self.assertFalse(session.preview)
        panel.show_preview.setChecked(True)
        self.assertTrue(session.preview)
        self.assertTrue(panel.confirm())
        self.assertIsNone(m.sketch_modifier)
        self.assertIsNone(self.owner.sketch_modifier_panel)
        final = m.history_edit_graph.to_data()
        self.assertEqual([c['kind'] for c in m.history_edit_graph.feature_step(s).parameters['constraints']],['coincident'])
        self.assertEqual(len(m._constraint_changes),1)
        self.assertTrue(m.undo_solid())
        self.assertEqual(m.history_edit_graph.to_data(),original)
        self.assertTrue(m.redo_solid())
        self.assertEqual(m.history_edit_graph.to_data(),final)

    def test_datum_scope_draws_dimensions_but_cancel_never_changes_graph(self):
        graph,s = native_fixture()
        m = self.viewport(graph,s)
        m.set_history_selection([('point','mid'),('point','q')])
        panel = self.open(datum=True)
        session = panel.session
        self.assertFalse(panel.apply_button.isEnabled())
        panel.datum.setCurrentIndex(panel.datum.findData('mid'))
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(set(kinds(session.accepted)),{'horizontal_distance','vertical_distance'})
        self.assertGreaterEqual(len(session.preview),5)
        first = next(iter(panel.items.values()))[0]
        self.assertTrue(first.toolTip(0))
        self.assertEqual(m.history_edit_graph.to_data(),graph.to_data())
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(session.preview)
        self.assertIsNone(m.sketch_modifier)
        self.assertEqual(m.history_edit_graph.to_data(),graph.to_data())
        self.assertFalse(m._constraint_changes)

    def test_whole_visible_scope_is_explicit_and_never_uses_hidden_construction(self):
        graph,s = sketch_graph({'a':[0.,0.],'b':[6.,.01],'c':[0.,2.],'d':[6.,2.]},
                               [line('a','b',construction=True),line('c','d')])
        m = self.viewport(graph,s)
        m.set_sketch_display('construction',False)
        m.set_history_selection([])
        panel = self.open()
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertFalse(panel.session.options)
        panel.whole.setChecked(True)
        self.assertEqual({c.index for c in panel.session.curves},{1})
        self.assertEqual(kinds(panel.session.accepted),['horizontal'])
        self.assertEqual(m.history_selection_items,[])
        self.assertEqual(m.history_edit_graph.to_data(),graph.to_data())
        panel.whole.setChecked(False)
        self.assertFalse(panel.session.options)
        self.assertFalse(panel.apply_button.isEnabled())
        self.owner.stop_sketch_modifier()


    def test_symmetry_scope_requires_axis_click_and_preserves_reference_geometry(self):
        points = {'s':[0.,-4.],'t':[0.,5.],'a':[-2.,0.],'b':[2.,.01]}
        graph,s = sketch_graph(points,[line('s','t',construction=True)],
                               [fixed(n,points[n]) for n in ('s','t')])
        m = self.viewport(graph,s)
        m.set_history_selection([('entity',0),('point','a'),('point','b')])
        panel = self.open()
        panel.scope.setCurrentIndex(panel.scope.findData('symmetry'))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('symmetry axis',panel.message.text())
        panel.axis.setCurrentIndex(1)
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertEqual(kinds(panel.session.accepted),['symmetric'])
        self.assertTrue(panel.confirm())
        state = state_of(m.history_edit_graph,s)
        np.testing.assert_allclose(state.points['a']*[-1.,1.],state.points['b'],atol=1.e-7)
        np.testing.assert_allclose(state.points['s'],points['s'],atol=1.e-12)


    def test_stale_selection_cannot_apply_into_mutated_draft(self):
        graph,s = native_fixture()
        m = self.viewport(graph,s)
        m.set_history_selection([('entity',0),('entity',1)])
        panel = self.open()
        self.assertTrue(panel.apply_button.isEnabled())
        m.history_edit_graph.edit(s,name='Different after review')
        self.assertFalse(panel.confirm())
        self.assertEqual(m.history_edit_graph.feature_step(s).name,'Different after review')
        self.assertFalse(m._constraint_changes)
        self.owner.stop_sketch_modifier()

    def test_hidden_and_trimmed_edges_cannot_supply_a_native_proposal(self):
        graph,s = sketch_graph({'a':[0.,0.],'b':[6.,.01],'c':[0.,2.],'d':[6.,2.]},
                               [line('a','b',construction=True),line('c','d')])
        m = self.viewport(graph,s)
        m.set_history_selection([('entity',0),('entity',1)])
        m.set_sketch_display('construction',False)
        found, _ = collect_review_selection(m)
        self.assertEqual([item.index for item in found],[1])
        state = state_of(graph,s)
        curve = curves_of(graph,s,(0,))[0]
        self.assertFalse(_matches_drawn_curve(curve,cad.Edge.make_line((1.,0.,0.),(4.,0.,0.)),m,state))

    def test_higher_level_preview_can_select_and_measure_a_circle_by_name(self):
        graph,s = native_fixture()
        m = self.viewport(graph,s)
        m.set_history_selection([('entity',2)])
        panel = self.open()
        panel.scope.setCurrentIndex(panel.scope.findData('sizes'))
        self.assertTrue(panel.apply_button.isEnabled())
        p, = panel.session.accepted
        self.assertEqual(p.kind,'diameter')
        self.assertEqual(proposal_label(p,lambda v:v),'Diameter · q')
        self.assertTrue(panel.confirm())
        self.assertEqual(m.history_edit_graph.feature_step(s).parameters['constraints'][0]['kind'],'diameter')


if __name__ == '__main__':
    unittest.main()

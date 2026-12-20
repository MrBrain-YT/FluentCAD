"""Linearized mobility witnesses and non-editing viewport inspection."""

import math
import unittest

import numpy as np
from PySide6 import QtCore, QtTest

from UI.main.sketch_freedom_panel import SketchFreedomPanel
from UI.model.constraints import Constraint, solve_constraints
from UI.model.parametric_sketch import circle_radius_name
from UI.model.sketch_freedom_inspector import (
    MAX_WITNESSES, MobilityWitness, sketch_mobility, witness_segments,
)
import test_zz_sketch_relation_review as relation_fixture
from test_zz_sketch_relation_review import circle, fixed, line, sketch_graph, state_of


class FreedomWitnessTest(unittest.TestCase):
    def test_free_point_plane_fixed_point_and_diagonal_direction_are_distinct(self):
        ang = math.radians(35.)
        points = {'a':(0.,0.),'b':(5.*math.cos(ang),5.*math.sin(ang)),'free':(10.,10.)}
        result = solve_constraints(points,{},[
            Constraint('fixed',('a',),(0.,0.)),Constraint('line_angle',(('a','b'),),35.),
        ])
        self.assertEqual(result.status,'underconstrained')
        self.assertEqual(result.degrees_of_freedom,3)
        self.assertNotIn('a',result.point_directions)
        self.assertEqual(result.point_directions['free'],((1.,0.),(0.,1.)))
        (u,),expected = result.point_directions['b'],np.array([math.cos(ang),math.sin(ang)])
        np.testing.assert_allclose(u,expected,atol=1.e-6)
        np.testing.assert_array_equal(result.points['a'],points['a'])

    def test_mobility_is_not_global_independence_or_a_distance_promise(self):
        # Both endpoints can move along the global X direction and also
        # translate together in Y. Each local projection spans 2-D, while
        # the full sketch has only three, not four, independent freedoms.
        result = solve_constraints({'a':(0.,0.),'b':(4.,0.)},{},[
            Constraint('horizontal',(('a','b'),)),
        ])
        self.assertEqual(result.degrees_of_freedom,3)
        self.assertEqual(len(result.point_directions['a']),2)
        self.assertEqual(len(result.point_directions['b']),2)
        w, = sketch_mobility(result,[],['a'],[])
        self.assertEqual(len(witness_segments(w,.75)),10)

    def test_unsolved_constraints_do_not_publish_mobility_hints(self):
        result = solve_constraints({'a':(0.,0.)},{},[
            Constraint('fixed',('a',),(0.,0.)),Constraint('fixed',('a',),(3.,3.)),
        ])
        self.assertEqual(result.status,'conflict')
        self.assertEqual(result.point_directions,{})
        self.assertEqual(sketch_mobility(result,[],['a'],[]),())

    def test_fixed_centers_and_free_radii_do_not_infer_freedom_from_color(self):
        p = {'a':[0.,0.],'b':[4.,6.]}
        entries = [circle('a',1.5),circle('b',4.)]
        fixed_radius = {'kind':'diameter','entities':[['b',circle_radius_name(1)]],'value':8.}
        g,s = sketch_graph(p,entries,[fixed('a',p['a']),fixed_radius])
        state = state_of(g,s)
        found = sketch_mobility(state,entries,['a','b'],[0,1])
        self.assertEqual([x.key for x in found],[('point','b'),('radius','@circle:0')])
        self.assertEqual(found[1].radius,1.5)
        segments = witness_segments(found[1],20.)
        first,last = segments[0]
        self.assertAlmostEqual(np.linalg.norm(first),.73*1.5)
        self.assertAlmostEqual(np.linalg.norm(last),1.27*1.5)
        self.assertEqual(sketch_mobility(state,entries,[],[],points=True,radii=True),())

    def test_input_filter_and_invalid_glyph_sizes_are_bounded(self):
        state = solve_constraints({'a':(0.,0.)},{'@circle:0':2.},[])
        g = sketch_mobility(state,[circle('a',2.)],['outside'],[-1,0,1,'0'],points=True,radii=True)
        self.assertEqual(len(g),1)
        self.assertEqual(g[0].family,'radius')
        witness = MobilityWitness('z','point',(1.,2.),((1.,0.),))
        self.assertEqual(witness_segments(witness,float('nan')),())
        self.assertEqual(witness_segments(witness,0.),())


class FreedomViewportTest(unittest.TestCase):
    setUpClass = classmethod(relation_fixture.RelationReviewViewportTest.setUpClass.__func__)
    setUp = relation_fixture.RelationReviewViewportTest.setUp
    close_dialog = relation_fixture.RelationReviewViewportTest.close_dialog
    drop_panel = relation_fixture.RelationReviewViewportTest.drop_panel
    viewport = relation_fixture.RelationReviewViewportTest.viewport

    def _open(self):
        self.assertTrue(self.owner.start_sketch_freedom_inspection())
        panel = self.owner.sketch_modifier_panel
        self.addCleanup(self.drop_panel,panel)
        self.assertIsInstance(panel,SketchFreedomPanel)
        self.assertTrue(panel.property('anchorUnderCube'))
        self.assertIsNone(panel.apply_button)
        return panel

    def test_preview_counts_filters_focus_and_close_never_write_history(self):
        points = {'a':[0.,0.],'b':[6.,0.],'c':[4.,5.],'d':[-4.,-4.]}
        graph,s = sketch_graph(points,[line('a','b'),circle('c',1.5),circle('d',2.,construction=True)],
                               [fixed('a',points['a']),{'kind':'horizontal','entities':[['a','b']]}])
        m = self.viewport(graph,s)
        m.set_sketch_display('construction',False)
        m.set_history_selection([('entity',1),('point','b')])
        panel = self._open()
        session = panel.session
        data = m.history_edit_graph.to_data()
        self.assertTrue(session.preview)
        self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
        self.assertEqual([w.name for w in session.options if w.family=='radius'],['@circle:1'])
        self.assertEqual(len(next(w for w in session.options if w.name=='b').directions),1)
        panel.selected.setChecked(True)
        self.assertEqual({w.name for w in session.options},{'b','@circle:1'})
        radius = panel.witnesses.topLevelItem(1)
        panel.witnesses.setCurrentItem(radius)
        self.assertEqual(session.focus.family,'radius')
        self.assertEqual(len(session.preview),1)
        panel.radii.setChecked(False)
        self.assertEqual([w.name for w in session.options],['b'])
        self.assertEqual(m.history_edit_graph.to_data(),data)
        self.assertFalse(session.apply())
        self.assertFalse(session.confirm())
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertIsNone(m.sketch_modifier)
        self.assertFalse(session.preview)
        self.assertEqual(m.history_edit_graph.to_data(),data)
        self.assertEqual(m._constraint_changes,[])

    def test_many_points_cap_preview_without_changing_true_sketch_dof(self):
        points = {f'p{i:03}':[float(i),float(i%7)] for i in range(MAX_WITNESSES+3)}
        graph,s = sketch_graph(points,[line('p000','p001')])
        m = self.viewport(graph,s)
        panel = self._open()
        session = panel.session
        self.assertEqual(len(session.options),MAX_WITNESSES)
        self.assertEqual(session.remaining,3)
        self.assertEqual(session.state.degrees_of_freedom,2*len(points))
        self.assertIn(str(2*len(points)),panel.message.text())
        panel.points.setChecked(False)
        self.assertFalse(session.preview)
        self.assertEqual(panel.witnesses.topLevelItemCount(),0)
        self.assertEqual(m.history_edit_graph.to_data(),graph.to_data())


if __name__ == '__main__':
    unittest.main()

"""Mouse translation must sweep the assembled pose, including explicit children."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_zz_slider_contact_drive import fixture
from test_component_contact import with_policy
from test_nested_component_rigid_group import nested_fixture
from UI.model.component_contact import AXIAL_CYLINDER_SOLVER, BOX_GROUP_SOLVER, CLEARANCE_MM
from UI.model.component_graph import (
    AS_BUILT_JOINT_KIND, RIGID_GROUP_KIND, create_components_from_bodies, prepare_child_component,
)
from UI.model.component_origin_frame import ComponentOriginFrames
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import JOINT_FACE_CENTER, prepare_joint_face_center, prepare_joint_offset
from UI.model.mechanism_drag import prepare_mechanism_drag
from UI.model.rigid_joint import prepare_as_built_joint, prepare_rigid_group
from UI.model.snapshot import load_snapshot, save_snapshot


def joined(base, anchor, movers):
    source, args = prepare_rigid_group(base, anchor.id, [m.id for m in movers], include_children=True)
    step = Feature.create('Together', RIGID_GROUP_KIND, args, source)
    result = base.inserting(len(base.features), (step,))
    if step.id not in result.results:
        raise AssertionError(result.blocked)
    return result


def pair(**options):
    graph, slider, settings = fixture(**options)
    base = graph.before(slider.id)
    first, second = [step for step in base.features if step.kind == JOINT_FACE_CENTER]
    source, args = prepare_as_built_joint(base, second.id, first.id)
    step = Feature.create('Together', AS_BUILT_JOINT_KIND, args, source)
    group = base.inserting(len(base.features), (step,))
    return group.inserting(len(group.features), (settings,))


def nested_stop():
    # Only the tip of a grandchild can reach the external wall.
    solids = []
    for label, x, y in (('Anchor', 0, 0), ('Arm', 0, 10), ('Brace', 0, 20),
                        ('Tip', 10, 30), ('Wall', 20, 30)):
        solids.append(Feature.create(label, 'primitive', {
            'type': 'box', 'position': [x, y, 0.], 'dimensions': [2., 2., 2.]},
            solids[-1].id if solids else None))
    graph, _ = create_components_from_bodies(FeatureGraph(solids), [(i, solids[i].name) for i in (0, 1, 2, 4)])
    roots = [s.id for s in graph.features if s.kind == 'component_create']
    key = roots[0]
    for label in ('Tool', 'Probe'):
        graph, key = prepare_child_component(graph, graph.results[key].occurrence.identity, label)
    source = graph.latest_solid_id
    tip = Feature.create('Assign probe', 'component_assign', {
        'destination': key, 'body_ids': [graph.body_names[source][3]]}, source)
    graph = graph.inserting(len(graph.features), [tip])
    origins = []
    for body in graph.latest_solid.solids()[:3]:
        face = max(body.faces(), key=lambda f: f.normal_at().Z)
        i = next(i for i, f in enumerate(graph.latest_solid.faces()) if face.is_same(f))
        source, args = prepare_joint_face_center(graph, i)
        origins.append(Feature.create('Support', JOINT_FACE_CENTER, args, source))
    graph = graph.inserting(len(graph.features), origins)
    for frame in origins:
        graph = prepare_joint_offset(graph, frame.id, (0., 0., 0.), body_attached=True)
    group = joined(graph, origins[0], origins[1:])
    return with_policy(group, 'sets', (roots[0], roots[-1]), solver=BOX_GROUP_SOLVER)[0]


class ContactGroupDragTest(unittest.TestCase):
    def check_move(self, graph, pick, expected):
        plan = prepare_mechanism_drag(graph, pick)
        self.assertEqual(plan.groups, ((0, 1),))
        request = (0., 0., 80.)
        location, = plan.coordinates(request)
        self.assertAlmostEqual(location.position.Z, expected, places=6)
        before = graph.to_data()
        moved = plan.capture(request)
        self.assertEqual(before, graph.to_data())
        self.assertEqual(len(moved.features), len(graph.features) + 1)
        for result in (moved, FeatureGraph.from_data(moved.to_data())):
            self.assertFalse(result.blocked)
            for i, (a, b) in enumerate(zip(graph.latest_solid.solids(), result.latest_solid.solids(), strict=True)):
                self.assertAlmostEqual((b.center() - a.center()).Z, expected if i < 2 else 0., places=6)
        return moved

    def test_external_stop_from_either_body_and_no_tunneling(self):
        graph = pair()
        for i in (0, 1):
            moved = self.check_move(graph, i, 16. - 1.e-6)
            stopped = prepare_mechanism_drag(moved, 0)
            self.assertIs(stopped.capture((0., 0., 80.)), moved)
            self.assertAlmostEqual(stopped.coordinates((0., 0., -9.))[0].position.Z, -9.)

    def test_sets_exclude_the_near_stop_and_internal_pairs(self):
        self.check_move(pair(mode='sets', selected=('Fixed', 'Slide', 'Far stop')), 0, 36. - 1.e-6)
        self.check_move(pair(mode='sets', selected=('Fixed', 'Slide')), 1, 80.)

    def test_grandchild_of_anchor_is_the_only_body_that_hits_the_wall(self):
        graph = nested_stop()
        for pick in range(4):
            drag = prepare_mechanism_drag(graph, pick)
            self.assertEqual(drag.groups, ((0, 1, 2, 3),))
            request = (800., 0., 0.)
            self.assertAlmostEqual(drag.coordinates(request)[0].position.X, 8. - CLEARANCE_MM)
            moved = FeatureGraph.from_data(drag.capture(request).to_data())
            self.assertFalse(moved.blocked)
            for i, (a, b) in enumerate(zip(graph.latest_solid.solids(), moved.latest_solid.solids(), strict=True)):
                self.assertAlmostEqual((b.center() - a.center()).X, 8. - CLEARANCE_MM if i < 4 else 0.)
            reverse = prepare_mechanism_drag(moved, 3)
            self.assertIs(reverse.capture(request), moved)
            self.assertAlmostEqual(reverse.coordinates((-5., 0., 0.))[0].position.X, -5.)

    def test_nested_support_and_follower_survive_contact_capture_and_reload(self):
        base, anchor, movers, _, _, child, leaf, _ = nested_fixture()
        for fixed, other in ((anchor, movers[0]), (movers[0], anchor)):
            graph = joined(base, fixed, [other, movers[1]])
            graph, _ = with_policy(graph, 'all', [], solver=AXIAL_CYLINDER_SOLVER)
            plan = prepare_mechanism_drag(graph, 2)
            self.assertEqual(plan.groups, ((0, 1, 2, 3, 4),))
            self.assertIn(base.results[child].occurrence.identity, plan.carried_occurrences)
            moved = plan.capture((4., -3., 1.))
            old_frames = ComponentOriginFrames(graph)
            with TemporaryDirectory() as directory:
                path = Path(directory) / 'nested.fcad'
                save_snapshot(path, moved.latest_solid, [], [], feature_graph=moved)
                loaded = load_snapshot(path, include_feature_graph=True)[-1]
                self.assertFalse(loaded.blocked)
                self.assertEqual(loaded.to_data(), moved.to_data())
                self.assertEqual(prepare_mechanism_drag(loaded, 2).groups, plan.groups)
                frames = ComponentOriginFrames(loaded)
                for key in (child, leaf):
                    occurrence = base.results[key].occurrence.identity
                    old_frame, new_frame = old_frames.display_frame(occurrence), frames.display_frame(occurrence)
                    self.assertIsNotNone(new_frame)
                    for actual, expected in zip(new_frame.position - old_frame.position, (4., -3., 1.), strict=True):
                        self.assertAlmostEqual(actual, expected)

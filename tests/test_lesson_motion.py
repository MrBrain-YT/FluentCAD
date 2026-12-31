"""Verify lesson 06 against the distributed project, including the intentional overlap exercise."""

from math import cos, radians
from pathlib import Path
from unittest import TestCase

from UI.model.assembly_animation import AssemblyMotion
from UI.model.assembly_pose_preset import POSE_PRESET_KIND, apply_assembly_pose
from UI.model.feature_graph import FeatureGraph
from UI.model.interference import InterferenceBody, InterferenceProbe
from UI.model.mass_analysis import MassBook, MassCache
from UI.model.snapshot import load_snapshot


class MotionLessonTest(TestCase):
    @classmethod
    def setUpClass(cls):
        project = Path(__file__).resolve().parents[1] / 'example/Lessons/06-Motion-Analysis.fcad'
        cls.solid, _, _, cls.graph, view = load_snapshot(project, include_feature_graph=True, include_view=True)
        cls.analyses = MassBook.load(view['mass_analyses'])
        cls.presets = {step.name.split()[0]: step.id for step in cls.graph.steps_of_kind(POSE_PRESET_KIND)}

    def check_pose(self, graph, angle, lift):
        self.assertFalse(graph.blocked)
        self.assertEqual(AssemblyMotion(graph).initial, ((angle, -2*angle), (lift,)))
        solids = graph.latest_solid.solids()
        names = graph.body_names[graph.latest_solid_id]
        cache = MassCache()
        point = cache.evaluate(self.analyses.find('probe'), solids, names).center_mm
        self.assertAlmostEqual(point[0], 160*cos(radians(angle)))
        self.assertAlmostEqual(point[1], 0.)
        self.assertAlmostEqual(point[2], 59.167548+lift, places=5)
        self.assertAlmostEqual(cache.evaluate(self.analyses.find('arm'), solids, names).mass_kg,
                               .318963635, places=7)

    def overlaps(self, graph):
        scan = InterferenceProbe(InterferenceBody(i, str(i), body)
                                 for i, body in enumerate(graph.latest_solid.solids()))
        self.assertFalse(scan.setup_issues)
        volumes = []
        for pair in scan.checks():
            self.assertIsNone(pair.issue)
            if pair.result:
                volumes.append(pair.result.volume_mm3)
        return volumes

    def test_play_capture_and_recall(self):
        self.assertTrue(self.solid.is_valid)
        self.assertEqual(len(self.solid.solids()), 29)
        plan = AssemblyMotion(self.graph)
        self.assertTrue(plan.serial)
        _, frame = plan.frame(.25, plan.default_drivers)
        self.assertNotEqual(frame, plan.initial)
        graph = plan.capture(self.graph, plan.manual_pose(plan.default_drivers, (30., 10.)))
        self.check_pose(graph, 30., 10.)
        for name, angle, lift in (('A', 60., 0.), ('B', 15., 0.), ('Home', 40., 14.)):
            graph = apply_assembly_pose(graph, self.presets[name])
            self.check_pose(graph, angle, lift)
            self.assertFalse(self.overlaps(graph))

    def test_tip_interference_and_rebuild(self):
        graph = apply_assembly_pose(self.graph, self.presets['A'])
        original = graph.parameters
        graph.set_parameters(dict(original, tipLength='8 mm'))
        self.assertFalse(graph.blocked)
        volume, = self.overlaps(graph)
        self.assertAlmostEqual(volume, 240.593637, places=5)
        graph.set_parameters(dict(original, tipRadius='11 mm', targetRadius='20 mm'))
        self.assertFalse(graph.blocked)
        self.assertFalse(self.overlaps(graph))
        graph.set_parameters(original)
        rebuilt = FeatureGraph.from_data(graph.to_data())
        self.check_pose(rebuilt, 60., 0.)
        self.check_pose(apply_assembly_pose(rebuilt, self.presets['Home']), 40., 14.)

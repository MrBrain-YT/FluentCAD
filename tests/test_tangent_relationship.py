"""Saved Tangency relationship guards the complete native Slider motion interval."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import build123d as cad

from UI.model.component_graph import SLIDER_JOINT_KIND, new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import JOINT_FACE_CENTER, prepare_joint_face_center, prepare_joint_offset
from UI.model.rigid_joint import drive_slider_joint, prepare_slider_joint
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tangent_relationship import prepare_tangent_relationship


def fixture():
    wall = Feature.create('Tangent wall', 'primitive', {'type': 'box', 'dimensions': [10, 12, 30]})
    datum = Feature.create('Independent rail datum', 'primitive',
                           {'type': 'box', 'dimensions': [2, 2, 2], 'position': [7, 0, -30]}, wall.id)
    barrel = Feature.create('Moving cylinder', 'primitive',
                            {'type': 'cylinder', 'dimensions': [2, 4], 'position': [7, 0, 0]}, datum.id)
    graph = FeatureGraph([wall, datum, barrel])
    names = graph.body_names[barrel.id]
    component = Feature.create('Carrier', 'component_create', new_component_parameters('Carrier'))
    assign = Feature.create('Ownership', 'component_assign', {'destination': component.id, 'body_ids': [names[2]]}, barrel.id)
    graph = graph.inserting(len(graph.features), [component, assign])

    def anchor(index, label):
        part = graph.latest_solid
        face = next(f for f in part.solids()[index].faces()
                    if f.geom_type == cad.GeomType.PLANE and tuple(f.normal_at()) == (0., 0., 1.))
        index = next(j for j, f in enumerate(part.faces()) if face.is_same(f))
        source, parameters = prepare_joint_face_center(graph, index)
        return Feature.create(label, JOINT_FACE_CENTER, parameters, source)

    moving, fixed = anchor(2, 'Moving axis'), anchor(1, 'Fixed axis')
    graph = graph.inserting(len(graph.features), [fixed, moving])
    for step in (fixed, moving):
        graph = prepare_joint_offset(graph, step.id, (0, 0, 0), body_attached=True)
    source, args = prepare_slider_joint(graph, moving.id, fixed.id, distance=-6.,
                                        limits={'minimum': -6., 'maximum': 8.})
    slider = Feature.create('Slider', SLIDER_JOINT_KIND, args, source)
    graph = graph.inserting(len(graph.features), [slider])
    part = graph.latest_solid
    wall, _, barrel = part.solids()
    plane = next(f for f in wall.faces() if tuple(f.normal_at()) == (1., 0., 0.))
    cylinder = next(f for f in barrel.faces() if f.geom_type == cad.GeomType.CYLINDER)
    indices = tuple(next(j for j, face in enumerate(part.faces()) if face.is_same(selected))
                    for selected in (cylinder, plane))
    return graph, slider, indices


class TangentRelationshipTest(unittest.TestCase):
    def test_solved_motion_retains_tangency_and_blocks_out_of_face_limits(self):
        graph, slider, indices = fixture()
        tangent, proof = prepare_tangent_relationship(graph, indices)
        constrained = graph.inserting(len(graph.features), [tangent])
        self.assertIs(constrained.latest_solid, graph.latest_solid)
        self.assertEqual(constrained.results[tangent.id], proof)
        self.assertEqual((proof.minimum, proof.maximum), (-6., 8.))
        moved = drive_slider_joint(constrained, slider.id, 8.)
        self.assertEqual(moved.results[tangent.id], proof)
        self.assertTrue(graph.latest_solid.solids()[0].is_same(moved.latest_solid.solids()[0]))
        with self.assertRaisesRegex(ValueError, 'boundary'):
            drive_slider_joint(constrained, slider.id, 0., limits={'minimum': -6., 'maximum': 13.})
        self.assertIn(tangent.id, constrained.results)

    def test_suppression_releases_limit_and_the_archive_retains_exact_selected_faces(self):
        graph, slider, indices = fixture()
        tangent, proof = prepare_tangent_relationship(graph, indices)
        constrained = graph.inserting(len(graph.features), [tangent])
        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc, 'slider-tangent.fcad')
            save_snapshot(path, constrained.latest_solid, [], [], feature_graph=constrained)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 103)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(restored.results[tangent.id], proof)
        self.assertEqual(restored.features[-1].parameters, tangent.parameters)
        suppressed = restored.replacing(replace(tangent, suppressed=True))
        moved = drive_slider_joint(suppressed, slider.id, 13., limits={'minimum': -6., 'maximum': 13.})
        self.assertNotIn(tangent.id, moved.results)
        self.assertIn(slider.id, moved.results)

    def test_missing_limits_reject_the_new_relationship_without_editing_pose(self):
        graph, slider, indices = fixture()
        unbounded = drive_slider_joint(graph, slider.id, -6., limits={})
        with self.assertRaisesRegex(ValueError, 'minimum and maximum'):
            prepare_tangent_relationship(unbounded, indices)

"""Reproject a live component origin without altering unrelated profiles."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature
from UI.model.sketch_line_snap import PROJECTED_ORIGIN_COINCIDENT
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_origin_placement_review import reviewed_design


def design(*, construction=True, related=False, both=False, with_extrude=True):
    graph, sketch, link, placement, _, _ = reviewed_design()
    target = Feature.create('Shifted XY for origin guide', 'datum_plane', {'origin': [7., 2., 4.]})
    index = graph.features.index(graph.feature_step(sketch.id))
    graph = graph.inserting(index, [target])
    params = deepcopy(graph.feature_step(sketch.id).parameters)
    params.update(points={'a': [9., 7.], 'b': [13., 7.], 'c': [13., 10.], 'd': [9., 10.],
                          'origin-end': [0., 0.], 'free-end': [18., 11.]},
                  entities=[{'type': 'line', 'points': list('abcda')},
                            {'type': 'line', 'points': ['origin-end','free-end'], 'construction': construction}],
                  constraints=[{'kind': PROJECTED_ORIGIN_COINCIDENT, 'entities': ['origin-end',link['id']]}])
    if related:
        params['entities'].append({'type':'line','points':['a','origin-end'],'construction':True})
    if both:
        params['points']['another'] = [-11., 13.]
        params['points']['origin-alt'] = [0., 0.]
        params['entities'].append({'type':'line','points':['another','origin-alt'],'construction':True})
        params['constraints'].append({'kind':PROJECTED_ORIGIN_COINCIDENT, 'entities':['origin-alt',link['id']]})
    graph.edit(sketch.id,parameters=params)
    profile = graph.results[sketch.id].profile_keys[0]
    extrude = Feature.create('Unaffected native rectangle extrusion', 'extrude',
                             {'profile_key': profile, 'distance': 5.}, sketch.id)
    if with_extrude:
        graph = graph.inserting(len(graph.features),[extrude])
    return graph, sketch, target, extrude, link, placement


class RedefineComponentOriginGuidesTest(unittest.TestCase):
    def test_explicit_reprojection_keeps_origin_bindings_profile_and_body_identity(self):
        graph, sketch, target, extrude, link, placement = design(both=True)
        baseline = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'changes the local projected geometry'):
            redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True)
        result = redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), baseline)
        self.assertEqual(result.reprojected_origin_guides, 2)
        self.assertEqual(result.reprojected_links, (link['id'],))
        self.assertEqual(result.resized_extrusions, ())
        before, after = graph.results[sketch.id], result.graph.results[sketch.id]
        self.assertEqual(before.profile_keys, after.profile_keys)
        self.assertEqual(result.graph.body_names[extrude.id],graph.body_names[extrude.id])
        self.assertAlmostEqual(result.graph.latest_solid.volume, graph.latest_solid.volume, places=7)
        self.assertAlmostEqual(after.profiles[0].area,12.)
        solved = after.constraint_status.points
        for key in ('origin-end','origin-alt'):
            np.testing.assert_allclose(solved[key], [-3., -5.], atol=1e-8)
            self.assertFalse(np.allclose(before.constraint_status.points[key], solved[key]))
        for key in ('a','b','c','d','free-end','another'):
            np.testing.assert_allclose(solved[key], before.constraint_status.points[key], atol=1e-9)
        for actual, baseline_entry in zip(result.graph.feature_step(sketch.id).parameters['constraints'],
                                          graph.feature_step(sketch.id).parameters['constraints'],strict=True):
            self.assertEqual(actual,baseline_entry)
        with TemporaryDirectory() as work:
            file = Path(work,'Origin guides after plane change.fcad')
            save_snapshot(file,result.graph.latest_solid,[],[],feature_graph=result.graph)
            reopened = load_snapshot(file,include_feature_graph=True)[-1]
        self.assertEqual(result.graph.to_data(),reopened.to_data())
        reopened.edit(placement.id,parameters={**placement.parameters,'translation':[10.,8.,12.]})
        solved = reopened.results[sketch.id].constraint_status.points
        np.testing.assert_allclose(solved['origin-end'], [3., 6.], atol=1e-8)
        np.testing.assert_allclose(solved['origin-alt'], [3., 6.], atol=1e-8)
        self.assertAlmostEqual(reopened.latest_solid.volume,result.graph.latest_solid.volume,places=7)

    def test_ordinary_or_shared_endpoint_is_refused_without_mutation(self):
        for arguments in ({'construction':False}, {'related':True}):
            with self.subTest(arguments=arguments):
                graph, sketch, target, *_ = design(with_extrude=False, **arguments)
                original = graph.to_data()
                with self.assertRaisesRegex(ValueError,'Only independent construction lines'):
                    redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True,allow_reproject=True)
                self.assertEqual(graph.to_data(),original)

    def test_panel_previews_changed_guide_count_and_clears_without_confirming(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, *_ = design()
        baseline = graph.to_data()
        previews = []
        panel = SketchRedefinePlaneDialog(graph,sketch.id,preview=previews.append)
        self.addCleanup(panel.deleteLater)
        panel.allow_reorient.setChecked(True)
        panel.plane.setCurrentIndex(panel.plane.findData(target.id))
        self.assertFalse(panel.confirm.isEnabled())
        panel.allow_reproject.setChecked(True)
        self.assertTrue(panel.confirm.isEnabled())
        self.assertIn('Construction lines following reprojected component origins: 1.', panel.review_label.text())
        self.assertEqual(previews[-1].reprojected_origin_guides, 1)
        self.assertEqual(graph.to_data(), baseline)
        panel.reject()
        app.processEvents()
        self.assertIsNone(previews[-1])

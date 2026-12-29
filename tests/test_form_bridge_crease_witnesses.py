"""The viewport shows only native continued creases and their original owners."""
from dataclasses import replace
from unittest import TestCase

import numpy as np
from OCP.BRep import BRep_Tool
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature
from UI.model.form_bridge import FORM_BRIDGE_KIND, build_form_bridge
from UI.model.form_bridge_crease_witnesses import reviewed_form_bridge_creases
from UI.model.form_plane import build_form_plane
from UI.model.form_transverse_crease_bridge import build_transverse_creased_bridge_face
from UI.model.surface_body import SurfaceBody
from test_form_bridge_mixed_crease import mixed_fixture, longitudinal
from test_form_bridge_repair import repair_fixture
from test_form_bridge_transverse_crease import transverse_fixture
from UI.model.form_transverse_crease_bridge import MIXED_DONOR_CREASE
import test_form_bridge_finish_surface as hosted


def surface(body):
    return BRep_Tool.Surface_s(body.face.wrapped)


class FormBridgeCreaseWitnessTest(TestCase):
    def test_one_sided_owners_and_native_samples_in_a_tilted_frame(self):
        for axis in ('u', 'v'):
            with self.subTest(axis=axis):
                graph, first, last, bridge = mixed_fixture(axis)
                plane = Feature.create('Tilted stock', 'datum_plane',
                                       {'origin':[2., -3., 6.], 'normal':[0., 1., 1.], 'x_dir':[1., 0., 0.]})
                graph = graph.inserting(0, [plane])
                graph = graph.replacing(replace(first, input_id=plane.id))
                graph = graph.replacing(replace(last, input_id=plane.id))
                ids = first.id, last.id
                donors = tuple(graph.results[key] for key in ids)
                built = build_form_bridge(bridge, graph.features, graph.results)
                low, high = reviewed_form_bridge_creases(built,ids,donors,axis)
                coordinate = 'v' if axis == 'u' else 'u'
                self.assertEqual((low.axis, low.station, low.start_owner, low.end_owner), (coordinate,.38,None,ids[1]))
                self.assertEqual((high.axis, high.station, high.start_owner, high.end_owner), (coordinate,.61,ids[0],None))
                self.assertEqual(low.owned_points, (low.samples[-1],))
                self.assertEqual(high.owned_points, (high.samples[0],))
                for path in (low, high):
                    self.assertGreaterEqual(len(path.samples), 65)
                    for index, station in ((0,0.),(-1,1.)):
                        uv=(station,path.station) if axis=='u' else (path.station,station)
                        np.testing.assert_allclose(path.samples[index],surface(built).Value(*uv).Coord(),atol=1.e-9)
                self.assertNotEqual(low.samples[0][2], low.samples[-1][2])

    def test_equal_opposite_angles_preserve_both_owners_at_a_shared_station(self):
        first, last = transverse_fixture(second_angle=-12.)
        donors = tuple(build_form_plane(args) for args in (first,last))
        body = SurfaceBody(build_transverse_creased_bridge_face(first,last,curvature=True), FORM_BRIDGE_KIND)
        crease, = reviewed_form_bridge_creases(body,('one','two'),donors,'u')
        self.assertEqual((crease.axis,crease.station,crease.start_owner,crease.end_owner),('v',.61,'one','two'))
        self.assertEqual(crease.owned_points, (crease.samples[0],crease.samples[-1]))
        self.assertFalse(any(np.isnan(point).any() for point in crease.samples))

    def test_missing_crease_wrong_axis_moved_source_or_reversed_donors_are_refused(self):
        first, last = transverse_fixture(second_station=.37)
        donors = tuple(build_form_plane(args) for args in (first,last))
        body = SurfaceBody(build_transverse_creased_bridge_face(first,last), FORM_BRIDGE_KIND)
        flat = {key:value for key,value in last.items() if key != 'crease'}
        with self.assertRaisesRegex(ValueError, 'exact source crease stations'):
            reviewed_form_bridge_creases(body,('one','two'),(donors[0],build_form_plane(flat)),'u')
        with self.assertRaisesRegex(ValueError, 'exact source crease stations'):
            reviewed_form_bridge_creases(body,('one','two'),donors,'v')
        moved = build_form_plane({**last, 'origin':[24.,0.,3.1]})
        with self.assertRaisesRegex(ValueError, 'verified source boundary'):
            reviewed_form_bridge_creases(body,('one','two'),(donors[0],moved),'u')
        with self.assertRaisesRegex(ValueError, 'verified source boundary'):
            reviewed_form_bridge_creases(body,('two','one'),donors[::-1],'u')


class FormBridgeCreaseWitnessDialogTest(TestCase):
    setUpClass = classmethod(hosted.FormBridgeFinishSurfaceTest.setUpClass.__func__)
    setUp = hosted.FormBridgeFinishSurfaceTest.setUp
    run_review = hosted.FormBridgeFinishSurfaceTest.run_review
    layers = ('form-bridge-crease-paths','form-bridge-crease-source-ends')

    def check_preview(self, count, owners):
        for index,name in enumerate(self.layers):
            actor=self.plotter.actors[name]
            self.assertFalse(actor.GetPickable())
            self.assertFalse(actor.GetUseBounds())
            mesh=actor.GetMapper().GetInput()
            if index:
                self.assertEqual(mesh.GetNumberOfPoints(),owners)
                self.assertEqual(mesh.GetNumberOfVerts(),owners)
            else:
                self.assertEqual(mesh.GetNumberOfLines(),count)
                self.assertGreaterEqual(mesh.GetNumberOfPoints(),65*count)

    def test_edit_shows_original_endpoints_and_clears_on_mismatch_and_cancel(self):
        graph, first, last, request = mixed_fixture('v')
        graph = graph.inserting(2,[request])
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.scene.sync(graph)
        camera=tuple(self.plotter.camera_position)

        def preview(pane,buttons,_surface):
            legend=pane.findChild(QtWidgets.QLabel,'formBridgeCreaseLegend')
            selector=pane.findChild(QtWidgets.QComboBox,'formBridgeEnd')
            commit=buttons.button(QtWidgets.QDialogButtonBox.Ok)
            self.assertTrue(commit.isEnabled())
            self.assertFalse(legend.isHidden())
            self.assertIn('Жёлтым',legend.text())
            self.assertIn('U=0.38, U=0.61',legend.text())
            self.check_preview(2,2)
            points=self.plotter.actors[self.layers[1]].GetMapper().GetInput()
            targets=(surface(graph.results[last.id]).Value(.38,0.).Coord(),
                     surface(graph.results[first.id]).Value(.61,1.).Coord())
            for i,target in enumerate(targets):
                np.testing.assert_allclose(points.GetPoint(i),target,atol=1.e-6)
            selector.setCurrentIndex(selector.findData(first.id))
            self.assertFalse(commit.isEnabled())
            self.assertTrue(legend.isHidden())
            self.assertFalse(any(name in self.plotter.actors for name in self.layers))
            selector.setCurrentIndex(selector.findData(last.id))
            self.check_preview(2,2)
            self.assertEqual(tuple(self.plotter.camera_position),camera)
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()

        self.assertFalse(self.run_review(preview,edit_id=request.id))
        self.assertFalse(any(name in self.plotter.actors for name in self.layers))
        self.assertIs(self.manager.parametric_graph,graph)
        self.assertFalse(self.manager.graph_undo)

    def test_repair_reveals_only_verified_tangent_crease_after_curvature_refusal(self):
        graph, first, last, request = repair_fixture()
        first=replace(first,parameters={**first.parameters,'creases':[
            longitudinal('u',.31,5.),longitudinal('v',.61,8.)]})
        graph=graph.replacing(first)
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.scene.sync(graph)

        def preview(pane,buttons,_surface):
            pane.findChild(QtWidgets.QCheckBox,'formBridgeWarped').setChecked(True)
            pane.findChild(QtWidgets.QCheckBox,'formBridgeMixedCrease').setChecked(True)
            self.check_preview(1,1)
            curvature=pane.findChild(QtWidgets.QCheckBox,'formBridgeCurvature')
            curvature.setChecked(True)
            repair=pane.findChild(QtWidgets.QPushButton,'formBridgeRepairTangent')
            commit=buttons.button(QtWidgets.QDialogButtonBox.Ok)
            self.assertFalse(commit.isEnabled())
            self.assertFalse(repair.isHidden())
            self.assertFalse(any(name in self.plotter.actors for name in self.layers))
            repair.click()
            self.assertFalse(curvature.isChecked())
            self.assertTrue(commit.isEnabled())
            self.check_preview(1,1)
            self.assertEqual(self.manager.parametric_graph.to_data(),graph.to_data())
            commit.click()

        self.assertTrue(self.run_review(preview))
        self.assertFalse(any(name in self.plotter.actors for name in self.layers))
        self.assertTrue(self.manager.parametric_graph.features[-1].parameters[MIXED_DONOR_CREASE])
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),graph.to_data())

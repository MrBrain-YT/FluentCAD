"""Names of tilted Extended construction planes follow an on-plane visible anchor."""
from unittest import TestCase

import numpy as np
import pyvista as pv
import vtk

from UI.model.ActionManager import ActionManager
from UI.model.construction_display import (
    ExtentFrame, extended_datum_frame, extended_datum_label_anchor, extended_datum_points,
)
from UI.model.datum_plane_labels import DatumLabelMirror, _label_margins
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.viewport_actor_mirror import ViewportActorMirror


TILTED = ExtentFrame((13.143544555285754, 9.66509362077916, -6.976509009353615),
                    (0., .8692800900670072, .4943198610344277),
                    (-.5411730990209432, .4156791165233446, -.7309873794960077))


def display(renderer, point):
    renderer.SetWorldPoint(*point, 1.)
    renderer.WorldToDisplay()
    return np.asarray(renderer.GetDisplayPoint())


def perspective(renderer):
    camera = renderer.GetActiveCamera()
    camera.SetPosition(30., -20., 80.)
    camera.SetFocalPoint(0., 0., 0.)
    camera.SetViewUp(0., 1., 0.)
    camera.SetParallelProjection(False)
    camera.SetViewAngle(45.)
    camera.SetClippingRange(2., 125.)
    return camera


def extended_plane(manager, frame=TILTED):
    normal = np.cross(frame.along, frame.across)
    feature = Feature.create('Datum', 'datum_plane', {'origin': list(frame.origin), 'normal': list(map(float, normal)),
                                                        'x_dir': list(frame.along), 'display_extent': 'extended'})
    manager.install_parametric_graph(FeatureGraph([feature]), allow_empty=True, preserve_camera=True)
    manager.set_datum_plane_visible(feature.id, True)
    return feature


class ExtendedDatumVisibleCaptionTest(TestCase):
    def test_tilted_rectangle_anchor_beyond_clip_uses_actual_inside_plane_section(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        plotter.renderer.SetViewport(.10, .12, .92, .91)
        camera = perspective(plotter.renderer)
        points = extended_datum_points(plotter.renderer, TILTED)
        old = points.mean(axis=0) + .65 * (points[-1] - points.mean(axis=0))
        # Deliberately use a point outside the near/far range for a robust
        # asymmetric inset witness, and prove that the correct result is
        # still in the exact tilted datum, not a screen-only clamp.
        normal = np.cross(TILTED.along, TILTED.across)
        outside = np.asarray(TILTED.origin) + 600. * np.asarray(TILTED.across)
        anchor = extended_datum_label_anchor(plotter.renderer, TILTED, outside, (11., 41., 12., 22.))
        x, y = plotter.renderer.GetOrigin()
        w, h = plotter.renderer.GetSize()
        self.assertIsNotNone(anchor)
        self.assertAlmostEqual(float(np.dot(np.asarray(anchor) - TILTED.origin, normal)), 0., places=9)
        u, v, z = display(plotter.renderer, anchor)
        self.assertTrue(x + 11. <= u < x + w - 41. and y + 12. <= v < y + h - 22. and 0. < z < 1.)
        self.assertEqual(extended_datum_label_anchor(plotter.renderer, TILTED, anchor, (11., 41., 12., 22.)),
                         anchor)
        self.assertIsNone(extended_datum_label_anchor(plotter.renderer, TILTED, old, (w, 0., 0., 0.)))
        self.assertEqual(camera.GetClippingRange(), (2., 125.))

    def test_primary_label_renders_in_visible_section_and_tracks_camera_without_edit(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        feature = extended_plane(manager)
        plotter.set_background('#334655')
        plotter.show(auto_close=False)
        camera = perspective(plotter.renderer)
        renderer, label, plane = manager.datum_plane_labels.entries[feature.id]
        frame = extended_datum_frame(plane)
        rectangle = extended_datum_points(renderer, frame)
        center = rectangle.mean(axis=0)
        old = center + .65 * (rectangle[-1] - center)
        self.assertGreater(display(renderer, old)[2], 1.)
        graph_before = manager.parametric_graph.to_data()
        self.assertTrue(plane.GetPickable())
        plotter.render()
        shown = plotter.screenshot(return_img=True).copy()
        self.assertTrue(label.GetVisibility())
        anchor = label.GetPosition()
        self.assertGreater(float(np.linalg.norm(np.asarray(anchor) - old)), 1.)
        px, py, depth = display(renderer, anchor)
        self.assertTrue(8. < px < 550. and 8. < py < 422. and 0. < depth < 1.)
        self.assertAlmostEqual(np.dot(np.asarray(anchor) - frame.origin, np.cross(frame.along, frame.across)),
                               0., places=9)
        manager.datum_plane_labels.set_visible(False)
        plotter.render()
        hidden = plotter.screenshot(return_img=True)
        changed = np.any(np.abs(shown[..., :3].astype(int) - hidden[..., :3].astype(int)) > 30, axis=2)
        ys, xs = np.nonzero(changed)
        self.assertGreater(len(ys), 30)
        self.assertLess(float(np.min(np.abs(xs - px))), 9.)
        self.assertLess(float(np.min(np.abs(shown.shape[0] - 1 - ys - py))), 9.)
        self.assertTrue(plane.GetVisibility())
        manager.datum_plane_labels.set_visible(True)
        camera.SetClippingRange(2., 12.)
        plotter.render()
        self.assertFalse(label.GetVisibility())
        self.assertTrue(plane.GetVisibility())
        self.assertEqual(manager.parametric_graph.to_data(), graph_before)

    def test_hidden_primary_caption_does_not_hide_secondary_with_own_visible_section(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        feature = extended_plane(manager)
        primary, label, source = manager.datum_plane_labels.entries[feature.id]
        secondary = vtk.vtkRenderer()
        secondary.SetViewport(.5, 0., 1., 1.)
        plotter.ren_win.AddRenderer(secondary)
        self.addCleanup(plotter.ren_win.RemoveRenderer, secondary)
        plotter.show(auto_close=False)
        primary_camera = perspective(primary)
        perspective(secondary)
        primary_camera.SetClippingRange(2., 12.)
        plotter.render()
        self.assertFalse(label.GetVisibility())
        self.assertTrue(source.GetVisibility())
        key = manager.datum_actor_name(feature.id)
        geometry = ViewportActorMirror(secondary)
        names = DatumLabelMirror(secondary)
        self.addCleanup(geometry.clear)
        self.addCleanup(names.close)
        geometry.sync({key: source})
        names.sync(manager.shared_datum_labels(), geometry)
        copy = names.entries[key].actor
        self.assertTrue(copy.GetVisibility())
        frame = extended_datum_frame(geometry.actor(key))
        rectangle = extended_datum_points(secondary, frame)
        center = rectangle.mean(axis=0)
        expected = extended_datum_label_anchor(secondary, frame, center + .65 * (rectangle[-1] - center),
                                               _label_margins(copy, plotter.ren_win.GetDPI()))
        np.testing.assert_allclose(copy.GetPosition(), expected, atol=1.e-9)
        manager.datum_plane_labels.set_visible(False)
        names.sync(manager.shared_datum_labels(), geometry)
        self.assertFalse(copy.GetVisibility())
        self.assertTrue(geometry.actor(key).GetVisibility())

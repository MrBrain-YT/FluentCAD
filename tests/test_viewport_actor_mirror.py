"""A new renderer gets real model geometry without the cost of a new mesh."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

import vtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.multi_view_scene import MultiViewScene
from UI.model.viewport_actor_mirror import ViewportActorMirror, copy_viewport_property


class ViewportActorMirrorTest(unittest.TestCase):
    def setUp(self):
        self.renderer = vtk.vtkRenderer()
        self.mirror = ViewportActorMirror(self.renderer)
        self.addCleanup(self.mirror.clear)
        self.mapper = vtk.vtkPolyDataMapper()
        self.shape = vtk.vtkCubeSource()
        self.mapper.SetInputConnection(self.shape.GetOutputPort())
        self.actor = vtk.vtkActor()
        self.actor.SetMapper(self.mapper)

    def test_props_keep_canonical_identity_and_share_mapper_only(self):
        self.actor.GetProperty().SetColor(.2, .7, .85)
        self.actor.SetPosition(2., 4., 8.)
        self.actor.RotateZ(20.)
        self.mirror.sync({'main_part': self.actor, 'ignore2d': vtk.vtkActor2D()})
        mirror = self.mirror.actor('main_part')
        self.assertIsNotNone(mirror)
        self.assertIsNone(self.mirror.actor('ignore2d'))
        self.assertNotEqual(mirror, self.actor)
        self.assertEqual(mirror.GetMapper(), self.mapper)
        self.assertNotEqual(mirror.GetProperty(), self.actor.GetProperty())
        self.assertEqual(mirror.GetProperty().GetColor(), (.2, .7, .85))
        expected, actual = self.actor.GetMatrix(), mirror.GetMatrix()
        for row in range(4):
            for col in range(4):
                self.assertAlmostEqual(expected.GetElement(row, col), actual.GetElement(row, col))
        self.actor.SetVisibility(False)
        self.actor.SetPickable(False)
        self.actor.GetProperty().SetOpacity(.2)
        self.mirror.sync({'main_part': self.actor})
        self.assertIs(self.mirror.actor('main_part'), mirror)
        self.assertFalse(mirror.GetVisibility() or mirror.GetPickable())
        self.assertAlmostEqual(mirror.GetProperty().GetOpacity(), .2)
        self.assertTrue(self.renderer.HasViewProp(mirror))

    def test_textured_property_copies_stock_edge_controls_on_pinned_vtk(self):
        source, target = self.actor.GetProperty(), vtk.vtkActor().GetProperty()
        texture = vtk.vtkTexture()
        source.SetORMTexture(texture)
        source.SetLineWidth(2.5)
        source.SetEdgeOpacity(.4)
        if hasattr(source, 'SetEdgeWidth'):
            source.SetEdgeWidth(3.5)
            source.SetUseLineWidthForEdgeThickness(False)
        count = texture.GetReferenceCount()
        for _ in range(2):
            copy_viewport_property(target, source)
            self.assertAlmostEqual(target.GetLineWidth(), 2.5)
            self.assertAlmostEqual(target.GetEdgeOpacity(), .4)
            self.assertEqual(target.GetTexture('materialTex'), texture)
            self.assertEqual(texture.GetReferenceCount(), count + 1)
            if hasattr(target, 'GetEdgeWidth'):
                self.assertAlmostEqual(target.GetEdgeWidth(), 3.5)
                self.assertFalse(target.GetUseLineWidthForEdgeThickness())
        source.RemoveTexture('materialTex')
        copy_viewport_property(target, source)
        self.assertIsNone(target.GetTexture('materialTex'))
        self.assertEqual(texture.GetReferenceCount(), count - 1)

    def test_swap_inputs_and_remove_expired_canonical_names(self):
        self.mirror.sync({'main_part': self.actor})
        previous = self.mirror.actor('main_part')
        second = vtk.vtkActor()
        second.SetMapper(self.mapper)
        self.mirror.sync({'main_part': second, 'preview': self.actor})
        self.assertFalse(self.renderer.HasViewProp(previous))
        self.assertTrue(self.renderer.HasViewProp(self.mirror.actor('main_part')))
        self.assertIsNotNone(self.mirror.actor('preview'))
        other_mapper = vtk.vtkPolyDataMapper()
        other_mapper.SetInputConnection(self.shape.GetOutputPort())
        second.SetMapper(other_mapper)
        self.mirror.sync({'main_part': second})
        self.assertIsNone(self.mirror.actor('preview'))
        self.assertEqual(self.mirror.actor('main_part').GetMapper(), other_mapper)
        self.mirror.clear()
        self.assertEqual(self.renderer.GetActors().GetNumberOfItems(), 0)

    def test_picks_are_scoped_to_native_pane_and_return_original_mesh_cell_ids(self):
        window = vtk.vtkRenderWindow()
        window.SetOffScreenRendering(True)
        window.SetSize(760, 420)
        window.AddRenderer(self.renderer)
        self.addCleanup(window.RemoveRenderer, self.renderer)
        self.renderer.SetViewport(.5, 0., 1., 1.)
        self.renderer.GetActiveCamera().SetPosition(0., 0., 5.)
        self.renderer.GetActiveCamera().SetFocalPoint(0., 0., 0.)
        self.renderer.GetActiveCamera().SetParallelProjection(True)
        self.renderer.GetActiveCamera().SetParallelScale(2.)
        self.renderer.ResetCameraClippingRange()
        self.mirror.sync({'main_part': self.actor})
        target = self.mirror.pick((570, 210))
        self.assertIsNotNone(target)
        self.assertEqual(target.name, 'main_part')
        self.assertGreaterEqual(target.cell_id, 0)
        self.assertAlmostEqual(target.position[2], .5)
        self.assertIsNone(self.mirror.pick((190, 210)))
        self.actor.SetVisibility(False)
        self.mirror.sync({'main_part': self.actor})
        self.assertIsNone(self.mirror.pick((570, 210)))

    def test_quad_reads_canonical_state_once_and_fans_out_changes(self):
        class CountedActor(vtk.vtkActor):
            inspections = 0

            def GetMapper(self):
                self.inspections += 1
                return super().GetMapper()

        class CountedMapper(vtk.vtkPolyDataMapper):
            reads = 0

            def GetInputDataObject(self, port, index):
                self.reads += 1
                return super().GetInputDataObject(port, index)

        window = vtk.vtkRenderWindow()
        window.SetSize(760, 420)
        window.AddRenderer(self.renderer)
        self.addCleanup(window.RemoveRenderer, self.renderer)
        self.shape.Update()
        mesh = self.shape.GetOutput()
        mapper = CountedMapper()
        mapper.SetInputData(mesh)
        source = CountedActor()
        source.SetMapper(mapper)
        self.renderer.AddActor(source)
        plotter = SimpleNamespace(ren_win=window, renderer=self.renderer, actors={'main_part': source})
        updates = []
        scene = MultiViewScene(plotter, after_mirror_sync=lambda renderer, _mirror: updates.append(renderer))
        self.addCleanup(scene.close)
        scene.set_layout('quad')
        scene.sync()  # Allow lazy VTK shader/property setup to settle.
        views = list(scene.secondary.values())
        props = [pane.mirror.actor('main_part') for pane in views]
        self.assertEqual(len(props), 3)
        self.assertEqual(len({prop.GetMapper() for prop in props}), 3)
        for prop in props:
            self.assertNotEqual(prop.GetMapper(), mapper)
            self.assertEqual(prop.GetMapper().GetInputDataObject(0, 0), mesh)

        updates.clear()
        source.inspections = mapper.reads = 0
        scene.sync()
        self.assertEqual((source.inspections, mapper.reads), (1, 1))
        self.assertEqual(updates, [])

        source.SetVisibility(False)
        source.SetPickable(False)
        source.SetPosition(2., -4., 7.)
        source.GetProperty().SetColor(.2, .4, .6)
        source.GetProperty().SetOpacity(.65)
        scene.sync()
        self.assertEqual(len(updates), 3)
        for prop in props:
            self.assertFalse(prop.GetVisibility() or prop.GetPickable())
            self.assertEqual(prop.GetProperty().GetColor(), (.2, .4, .6))
            self.assertAlmostEqual(prop.GetProperty().GetOpacity(), .65)
            self.assertEqual(tuple(prop.GetMatrix().GetElement(i, 3) for i in range(3)), (2., -4., 7.))

        updates.clear()
        mesh.Modified()
        scene.sync()
        self.assertEqual(len(updates), 3)

        scene.extra_geometry = lambda: {'dynamic_selection': source}
        scene.sync()
        self.assertTrue(all(pane.mirror.actor('dynamic_selection') is not None for pane in views))
        scene.extra_geometry = dict
        plotter.actors.clear()
        scene.sync()
        for pane, prop in zip(views, props):
            self.assertFalse(pane.renderer.HasViewProp(prop))
            self.assertIsNone(pane.mirror.actor('dynamic_selection'))


if __name__ == '__main__':
    unittest.main()

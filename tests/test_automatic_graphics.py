"""Automatic graphics uses completed native frames, not wall-clock or guessed GPU speed."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from PySide6 import QtCore,QtWidgets
import vtk

from UI.model.automatic_graphics import AutomaticGraphics
from UI.model.graphics_options import GraphicsOptions
from UI.main.graphics_menu import GraphicsMenu
from UI.main.preferences import preference_values


class NativeFrames:
    def __init__(self):
        self.window=vtk.vtkRenderWindow()
        self.renderer=vtk.vtkRenderer()
        self.window.AddRenderer(self.renderer)
        self.time=0.
        self.scene=('first document',)
        self.renderer.SetUseFXAA(True)
        self.renderer.SetUseDepthPeeling(True)
        self.renderer.SetMaximumNumberOfPeels(24)

    def now(self):
        return self.time

    def frame(self,duration):
        # Actual VTK observer events with deterministic completion time;
        # no GL or physical GPU is required for this state-machine test.
        self.window.InvokeEvent('StartEvent')
        self.time+=duration
        self.window.InvokeEvent('EndEvent')


class AutomaticGraphicsTest(unittest.TestCase):
    def make_controller(self):
        source=NativeFrames()
        controller=AutomaticGraphics(source.window,source.renderer,lambda:source.scene,clock=source.now)
        self.addCleanup(controller.close)
        return source,controller

    def test_sustained_slow_and_fast_frames_not_single_spikes_or_deferred_calls(self):
        source,controller=self.make_controller()
        for _ in range(6):source.frame(.2)
        self.assertTrue(source.renderer.GetUseFXAA())
        controller.configure(True)
        for t in (.05,.06,.008,.04,.05,.05):
            source.frame(t)
            self.assertTrue(source.renderer.GetUseFXAA())
        source.window.InvokeEvent('EndEvent') # no Start
        self.assertTrue(source.renderer.GetUseFXAA())
        source.frame(.04)
        self.assertFalse(source.renderer.GetUseFXAA())
        self.assertEqual(controller.level,1)
        self.assertTrue(source.renderer.GetUseDepthPeeling())
        self.assertEqual(source.renderer.GetMaximumNumberOfPeels(),24)
        for _ in range(controller.fast_frames-1):source.frame(.006)
        self.assertFalse(source.renderer.GetUseFXAA())
        source.frame(.006)
        self.assertTrue(source.renderer.GetUseFXAA())
        self.assertEqual(controller.level,0)
        self.assertEqual(controller.retry_frames,2*controller.fast_frames)
        # Backoff grows on repeating pressure, rather than oscillating.
        for _ in range(controller.slow_frames):source.frame(.06)
        self.assertFalse(source.renderer.GetUseFXAA())
        for _ in range(controller.fast_frames):source.frame(.006)
        self.assertFalse(source.renderer.GetUseFXAA())
        for _ in range(controller.fast_frames):source.frame(.006)
        self.assertTrue(source.renderer.GetUseFXAA())
        self.assertEqual(controller.retry_frames,4*controller.fast_frames)

    def test_context_switch_and_idle_analysis_restore_exact_requested_flags(self):
        source,controller=self.make_controller()
        controller.configure(True)
        for _ in range(controller.slow_frames):source.frame(.05)
        self.assertFalse(source.renderer.GetUseFXAA())
        source.scene=None
        source.frame(.05)
        self.assertTrue(source.renderer.GetUseFXAA())
        self.assertEqual(controller.level,0)
        for _ in range(20):source.frame(.1)
        self.assertTrue(source.renderer.GetUseFXAA())
        source.scene=('second document',)
        for _ in range(controller.slow_frames-1):source.frame(.08)
        self.assertTrue(source.renderer.GetUseFXAA())
        source.frame(.08)
        self.assertFalse(source.renderer.GetUseFXAA())
        source.scene=('third document',)
        source.window.InvokeEvent('StartEvent')
        self.assertTrue(source.renderer.GetUseFXAA())
        source.frame(.003)
        self.assertEqual(controller.retry_frames,controller.fast_frames)
        self.assertEqual(controller.level,0)

    def test_lighting_override_is_second_and_restores_before_antialiasing(self):
        source=NativeFrames()
        lighting=Mock()
        suspended=False
        def suspend(renderer):
            nonlocal suspended
            self.assertIs(renderer,source.renderer)
            if suspended:return False
            suspended=True
            return True
        def resume():
            nonlocal suspended
            self.assertTrue(suspended)
            suspended=False
        lighting.suspend_for_navigation.side_effect=suspend
        lighting.resume_after_navigation.side_effect=resume
        controller=AutomaticGraphics(source.window,source.renderer,lambda:source.scene,
                                     lighting=lighting,clock=source.now)
        self.addCleanup(controller.close)
        controller.configure(True)
        for _ in range(controller.slow_frames):source.frame(.06)
        lighting.suspend_for_navigation.assert_not_called()
        for _ in range(controller.slow_frames):source.frame(.06)
        self.assertTrue(suspended)
        self.assertEqual(controller.level,2)
        for _ in range(controller.fast_frames):source.frame(.005)
        self.assertFalse(suspended)
        self.assertFalse(source.renderer.GetUseFXAA())
        self.assertEqual(controller.level,1)
        for _ in range(controller.retry_frames):source.frame(.005)
        self.assertTrue(source.renderer.GetUseFXAA())
        self.assertEqual(controller.level,0)
        for _ in range(controller.slow_frames*2):source.frame(.06)
        self.assertTrue(suspended)
        controller.configure(False)
        self.assertFalse(suspended)
        self.assertTrue(source.renderer.GetUseFXAA())
        self.assertFalse(controller.observers)

    def test_cancelled_context_and_unpaired_events_never_accumulate_render_pressure(self):
        source,controller=self.make_controller()
        controller.configure(True)
        for _ in range(controller.slow_frames-1):source.frame(.05)
        # A document can switch from a callback before EndEvent. The
        # expensive frame must not count toward either document.
        source.window.InvokeEvent('StartEvent')
        source.time+=.1
        source.scene=('switched mid-frame',)
        source.window.InvokeEvent('EndEvent')
        self.assertTrue(source.renderer.GetUseFXAA())
        self.assertEqual(controller.slow,0)
        source.window.InvokeEvent('EndEvent')
        self.assertEqual(controller.slow,0)
        for _ in range(controller.slow_frames-1):source.frame(.08)
        self.assertTrue(source.renderer.GetUseFXAA())
        controller.configure(False)
        source.window.InvokeEvent('EndEvent')
        self.assertTrue(source.renderer.GetUseFXAA())
        self.assertIsNone(controller.started)
        self.assertEqual(controller.level,0)

    def test_respects_manual_antialias_off_and_detaches_observers(self):
        source,controller=self.make_controller()
        source.renderer.SetUseFXAA(False)
        controller.configure(True)
        self.assertEqual(len(controller.observers),2)
        for _ in range(20):source.frame(.3)
        self.assertEqual(controller.level,0)
        self.assertFalse(source.renderer.GetUseFXAA())
        controller.configure(True) # idempotent and no duplicate observers
        self.assertEqual(len(controller.observers),2)
        controller.close()
        self.assertFalse(controller.observers)
        self.assertFalse(source.renderer.GetUseFXAA())
        source.renderer.SetUseFXAA(True)
        for _ in range(20):source.frame(.3)
        self.assertTrue(source.renderer.GetUseFXAA())
        controller.configure(True)
        self.assertFalse(controller.observers)


class GraphicsPresetIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_automatic_preset_menu_persists_requested_settings_not_overrides(self):
        frames=NativeFrames()
        menu=QtWidgets.QMenu()
        self.addCleanup(menu.deleteLater)
        settings=Mock()
        navigation=Mock()
        view=SimpleNamespace(display='shaded',viewport_scene=SimpleNamespace(layout='single'))
        manager=SimpleNamespace(current_part=object(),parametric_graph=object(),sketch_editing=False,
                                selecting_sketch_plane=False,pending_sketch=False,interaction_locked=False)
        actor=vtk.vtkActor()
        cube=vtk.vtkCubeSource()
        mapper=vtk.vtkPolyDataMapper()
        mapper.SetInputConnection(cube.GetOutputPort())
        actor.SetMapper(mapper)
        render=Mock()
        owner=SimpleNamespace(
            plotter=SimpleNamespace(renderer=frames.renderer,ren_win=frames.window,actors={'main_part':actor},render=render),
            preferences={'quality':'Balanced','edges':True,'adaptive_navigation_graphics':True},
            mouse_navigation=navigation,settings=settings,view_controls=view,action_manager=manager,
        )
        graphics=GraphicsMenu(owner,menu,menu.addAction('Fit'))
        self.assertIsNotNone(graphics.automatic)
        self.addCleanup(graphics.automatic.close)
        graphics.automatic.clock=frames.now
        graphics.choose('Automatic')
        self.assertTrue(graphics.presets['Automatic'].isChecked())
        self.assertEqual(owner.preferences['quality'],'Automatic')
        self.assertEqual(owner.preferences['edges'],True)
        navigation.set_adaptive_graphics.assert_called_with(False,lighting=graphics.lighting)
        self.assertTrue(graphics.automatic.enabled)
        self.assertIsNotNone(graphics._automatic_context())
        settings.reset_mock();render.reset_mock()
        for _ in range(graphics.automatic.slow_frames):frames.frame(.06)
        self.assertFalse(frames.renderer.GetUseFXAA())
        self.assertTrue(graphics.effects['edges'].isChecked()) # requested preference
        self.assertTrue(owner.preferences['edges'])
        settings.setValue.assert_not_called()
        render.assert_not_called()
        manager.sketch_editing=True
        frames.frame(.1)
        self.assertTrue(frames.renderer.GetUseFXAA())
        self.assertEqual(graphics.automatic.level,0)
        manager.sketch_editing=False
        for _ in range(graphics.automatic.slow_frames):frames.frame(.06)
        self.assertFalse(frames.renderer.GetUseFXAA())
        graphics.choose('Quality')
        self.assertTrue(frames.renderer.GetUseFXAA())
        self.assertEqual(frames.renderer.GetMaximumNumberOfPeels(),24)
        self.assertFalse(graphics.automatic.enabled)
        self.assertFalse(graphics.automatic.observers)
        navigation.set_adaptive_graphics.assert_called_with(True,lighting=graphics.lighting)
        self.assertEqual(owner.preferences['quality'],'Quality')
        self.assertTrue(graphics.presets['Quality'].isChecked())

    def test_automatic_preset_saved_preference_and_custom_effect_change(self):
        options=GraphicsOptions.from_preferences({'quality':'Automatic','edges':True,
                                                   'advanced_transparency':True})
        self.assertEqual(options.preset,'Automatic')
        self.assertTrue(options.antialias)
        self.assertTrue(options.transparency)
        custom=options.change_effect('edges',False)
        self.assertEqual(custom.preset,'Custom')
        self.assertFalse(custom.antialias)
        self.assertEqual(custom.choose('Automatic').preset,'Automatic')
        self.assertTrue(custom.choose('Automatic').antialias)
        import tempfile
        with tempfile.TemporaryDirectory() as loc:
            settings=QtCore.QSettings(loc+'/prefs.ini',QtCore.QSettings.IniFormat)
            for key,value in options.preferences().items():
                settings.setValue('preferences/'+key,value)
            restored=GraphicsOptions.from_preferences(preference_values(settings))
            self.assertEqual(restored,options)

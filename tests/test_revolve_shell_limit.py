"""Revolve To Object stops on the complete native sewn shell."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import math
import unittest

import build123d as cad
from scipy.integrate import quad

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.revolve_surface_limit import REVOLVE_SHELL_LIMIT,REVOLVE_SHELL_LIMIT_ARCHIVE,revolve_to_finite_surface
from UI.model.surface_body import PATCH_KIND,OPEN_SHELL_STITCH_KIND,SurfaceBody,sew_open_shell
from UI.model.snapshot import save_snapshot,load_snapshot
from test_planar_patch_surface import _brep
from test_revolve_finite_surface_limit import profile
from test_sheet_base_flange import archive_version

ANGLE=math.radians(20.)


def shell(width=10.):
    first=cad.Face.make_rect(width,5.,cad.Plane((0.,5.,-2.5),x_dir=(0.,1.,0.),z_dir=(1.,0.,0.)))
    second=cad.Face.make_rect(width,5.,cad.Plane((0.,5.,2.5),x_dir=(0.,1.,0.),z_dir=(1.,0.,0.))).rotate(
        cad.Axis((0.,5.,0.),(0.,1.,0.)),20.)
    return sew_open_shell(SurfaceBody(first),SurfaceBody(second))


def native_panel(name,origin,normal):
    plane=Feature.create(name+' plane','datum_plane',{'origin':list(origin),'normal':list(normal),'x_dir':[0.,1.,0.]})
    sketch=Feature.create(name+' sketch','planar_sketch',{'points':dict(zip('abcd',[[-5.,-2.5],[5.,-2.5],[5.,2.5],[-5.,2.5]],strict=True)),
        'entities':[{'type':'line','points':list('abcda')}]},plane.id)
    panel=Feature.create(name,PATCH_KIND,{'profile_index':0},sketch.id)
    return plane,sketch,panel


def graph_fixture():
    a,b,first=native_panel('Lower',(0.,5.,-2.5),(1.,0.,0.))
    c,d,second=native_panel('Upper',(2.5*math.sin(ANGLE),5.,2.5*math.cos(ANGLE)),(math.cos(ANGLE),0.,-math.sin(ANGLE)))
    prefix=FeatureGraph([a,b,c,d])
    first=replace(first,parameters={'profile_key':prefix.results[b.id].profile_keys[0]})
    second=replace(second,parameters={'profile_key':prefix.results[d.id].profile_keys[0]})
    stop=Feature.create('Folded stopping shell',OPEN_SHELL_STITCH_KIND,{'second_surface_id':second.id},first.id)
    plane=Feature.create('XZ','datum_plane',{'normal':[0.,-1.,0.],'x_dir':[1.,0.,0.]})
    sketch=Feature.create('Profile','planar_sketch',{'points':dict(zip('abcd',[[4.,-1.],[6.,-1.],[6.,1.],[4.,1.]],strict=True)),
                   'entities':[{'type':'line','points':list('abcda')}]},plane.id)
    graph=FeatureGraph([a,b,first,c,d,second,stop,plane,sketch])
    step=Feature.create('Revolve to stitched shell','revolve',{
        'profile_index':0,'profile_count':1,'sketch_axis':'vertical',
        'target':{'kind':REVOLVE_SHELL_LIMIT,'feature_id':stop.id},'angle':360.,'operation':'new_body'},sketch.id)
    return graph,stop,sketch,step


def expected():
    return 5.*math.pi+quad(lambda z:quad(lambda r:r*math.acos(z*math.tan(ANGLE)/r),4.,6.,
                                      epsabs=1.e-10)[0],0.,1.,epsabs=1.e-10)[0]


class RevolveShellLimitTest(unittest.TestCase):
    def test_folded_cap_terminates_each_radial_station_with_exact_volume(self):
        target=shell()
        start=profile()
        before=(_brep(start),_brep(target.shell))
        axis=cad.Axis((0.,0.,0.),(0.,0.,1.))
        for reverse,volume in ((False,expected()),(True,40.*math.pi-expected())):
            result=revolve_to_finite_surface(start,axis,target,reverse)
            self.assertTrue(result.is_valid)
            self.assertAlmostEqual(result.volume,volume,places=6)
            terminal=[f for f in result.faces() if f.geom_type==cad.GeomType.PLANE and
                      any(abs(f.normal_at().dot(cap.normal_at()))>1.-1.e-9 for cap in target.shell.faces())]
            self.assertEqual(len(terminal),2)
        self.assertEqual((_brep(start),_brep(target.shell)),before)

    def test_incomplete_tolerant_and_changed_free_edge_shells_are_rejected(self):
        axis=cad.Axis((0.,0.,0.),(0.,0.,1.))
        exact=shell()
        with self.assertRaisesRegex(ValueError,'fully separate|fully stop'):
            revolve_to_finite_surface(profile(),axis,shell(2.),False)
        with self.assertRaisesRegex(ValueError,'without tolerant gaps'):
            revolve_to_finite_surface(profile(),axis,replace(exact,seam_gap_mm=.001),False)
        with self.assertRaisesRegex(ValueError,'unreviewed free edge'):
            revolve_to_finite_surface(profile(),axis,replace(exact,free_edges=exact.free_edges[:-1]),False)

    def test_exact_named_shell_dependency_archive_and_suppression(self):
        graph,stop,sketch,step=graph_fixture()
        self.assertSetEqual(feature_dependencies(step),{stop.id,sketch.id})
        built=graph.inserting(len(graph.features),[step])
        self.assertAlmostEqual(built.latest_solid.volume,expected(),places=6)
        self.assertIn(step.id,built.with_suppression([stop.id],True).blocked)
        with TemporaryDirectory() as loc:
            file=Path(loc,'shell-stop.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),REVOLVE_SHELL_LIMIT_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertAlmostEqual(loaded.latest_solid.volume,expected(),places=6)

    def test_actual_revolve_limit_dropdown_and_timeline_edit(self):
        from PySide6 import QtWidgets
        import pyvista as pv
        from UI.main.profile_operation_history import ProfileOperationHistory
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        graph,stop,sketch,step=graph_fixture()
        built=graph.inserting(len(graph.features),[step])
        manager.install_parametric_graph(built,reset_history=True)
        self.assertIn(step.parameters['target'],[record for _,record in manager.revolution_surfaces()])
        history=ProfileOperationHistory(manager,step)
        self.addCleanup(history.close)
        widget=QtWidgets.QWidget()
        self.addCleanup(widget.deleteLater)
        dialog=history.dialog(widget)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        self.assertEqual(dialog.direction.currentData(),'to_surface')
        self.assertEqual(dialog.limit_surface.currentData(),step.parameters['target'])
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.volume,expected(),places=6)
        dialog.flip_limit.setChecked(True)
        dialog.update_preview()
        self.assertAlmostEqual(dialog.result_shape.volume,40.*math.pi-expected(),places=6)
        dialog.reject()
        self.assertIs(manager.parametric_graph,built)

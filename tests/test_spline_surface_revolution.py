"""Native partial and full spline revolution with independent area law."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch
from zipfile import ZipFile

import build123d as cad
from OCP.BRep import BRep_Tool
from PySide6 import QtWidgets
from scipy.integrate import quad
import pyvista as pv

from UI.main.content import LayoutManager
from UI.main.offset_surface_dialog import RevolveSurfaceDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.split_face_review import native_face_area
from UI.model.surface_revolution import REVOLUTION_MODE,SPLINE_SURFACE_REVOLVE,SPLINE_SURFACE_REVOLVE_ARCHIVE
from test_revolve_surface import _axis_locations
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def design(*,last=4.):
    plane=Feature.create('Meridian','datum_plane',{})
    axis=Feature.create('Datum Y axis','datum_axis',_axis_locations())
    sketch=Feature.create('Quadratic meridian','planar_sketch',{
        'points':{'a':[3.,0.],'b':[5.,4.],'c':[last,8.]},
        'entities':[{'type':'nurbs','degree':2,'points':['a','b','c'],'weights':[1.,1.,1.],
                     'knots':[0.,0.,0.,1.,1.,1.]}],
    },plane.id)
    graph=FeatureGraph([plane,axis,sketch],{'travel':'76 deg'})
    key=graph.results[sketch.id].projectable_curves[0][0]
    feature=Feature.create('Spline revolution','revolve_surface',{
        'segment_key':key,'axis_selection':{'kind':'datum_axis','feature_id':axis.id},
        'angle':'travel',SPLINE_SURFACE_REVOLVE:True,
    },sketch.id)
    return graph,axis,sketch,feature


def radial_moment(offset=0.):
    return quad(lambda t:(3.+4.*t-3.*t*t-offset)*math.hypot(4.-6.*t,8.),0.,1.,epsabs=1.e-11)[0]


class SplineRevolutionGeometryTest(unittest.TestCase):
    def test_signed_direct_rotation_keeps_exact_area_native_shape_and_full_single_seam(self):
        graph,axis,section,step=design()
        partial=graph.inserting(len(graph.features),[step])
        positive=partial.results[step.id].face
        negative=partial.replacing(replace(step,parameters={**step.parameters,'angle':-76.})).results[step.id].face
        full=partial.replacing(replace(step,parameters={**step.parameters,'angle':360.,REVOLUTION_MODE:'full'}))
        body=full.results[step.id].face
        self.assertEqual(feature_dependencies(step),{axis.id,section.id})
        self.assertLess(positive.center().Z,0.)
        self.assertGreater(negative.center().Z,0.)
        for face,angle in ((positive,76.),(negative,76.),(body,360.)):
            self.assertEqual(face.geom_type,cad.GeomType.REVOLUTION)
            self.assertTrue(face.is_valid)
            self.assertAlmostEqual(native_face_area(face),math.radians(angle)*radial_moment(),places=6)
            self.assertEqual(sum(BRep_Tool.IsClosed_s(edge.wrapped,face.wrapped) for edge in face.edges()),int(angle==360.))
        for t in (.12,.37,.81):
            initial=cad.Vertex(3.+4.*t-3.*t*t,8.*t,0.)
            for theta in (0.,47.,124.,245.,317.):
                self.assertLess(body.distance_to(initial.rotate(cad.Axis.Y,theta)),1.e-6)

    def test_replay_after_datums_move_keeps_stable_axis_and_enforces_archive(self):
        graph,axis,section,step=design()
        result=graph.inserting(len(graph.features),[step])
        changed=result.replacing(replace(axis,parameters=_axis_locations(.8)))
        self.assertAlmostEqual(native_face_area(changed.results[step.id].face),
                               math.radians(76.)*radial_moment(.8),places=6)
        self.assertIn(step.id,changed.with_suppression([axis.id],True).blocked)
        with self.assertRaisesRegex(ValueError,'same plane'):
            result.replacing(replace(axis,parameters=_axis_locations(0.,.1)))
        folded,_,_,invalid=design(last=-1.)
        with self.assertRaisesRegex(ValueError,'one side'):
            folded.inserting(len(folded.features),[invalid])
        with TemporaryDirectory() as loc:
            path=Path(loc,'spline-revolve.fcad')
            save_snapshot(path,None,[],[],feature_graph=changed)
            self.assertEqual(archive_version(path),SPLINE_SURFACE_REVOLVE_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
            loaded.set_parameters({'travel':'105 deg'})
            self.assertAlmostEqual(native_face_area(loaded.results[step.id].face),
                                   math.radians(105.)*radial_moment(.8),places=6)
            with ZipFile(path) as archive:
                files={name:archive.read(name) for name in archive.namelist()}
            manifest=json.loads(files['manifest.json'])
            manifest['version']=SPLINE_SURFACE_REVOLVE_ARCHIVE-1
            files['manifest.json']=json.dumps(manifest)
            with ZipFile(path,'w') as old:
                for name,data in files.items():
                    old.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'spline Surface Revolve archive'):
                load_snapshot(path,include_feature_graph=True)


class SplineRevolutionViewportTest(unittest.TestCase):
    def test_actual_panel_review_and_signed_edit_reopen(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,axis,sketch,feature=design()
        plotter=pv.Plotter(off_screen=True,window_size=(540,440))
        self.addCleanup(plotter.close)
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.action_manager=manager
        owner.report_status=Mock()
        manager.show_browser_sketch(sketch.id)
        manager.set_datum_plane_visible(axis.id,True)
        datum=plotter.actors[manager.datum_actor_name(axis.id)]
        manager._toggle_scene_actor(datum,render=False)
        key=feature.parameters['segment_key']

        def accept(dialog):
            dialog.mode.setCurrentIndex(dialog.mode.findData('full'))
            self.assertTrue(dialog.update_preview(),dialog.message.text())
            self.assertIn('revolved-surface-preview',plotter.actors)
            self.assertIs(manager.parametric_graph,graph)
            dialog.accept()
            return dialog.result()

        with (patch.object(manager,'selected_sketch_operation_inputs',return_value=([],[(sketch.id,key)])),
              patch.object(RevolveSurfaceDialog,'exec',accept)):
            self.assertTrue(owner.open_revolve_surface())
        built=manager.parametric_graph
        step=built.features[-1]
        self.assertTrue(step.parameters[SPLINE_SURFACE_REVOLVE])
        self.assertEqual(step.parameters[REVOLUTION_MODE],'full')
        self.assertNotIn('revolved-surface-preview',plotter.actors)

        def edit(dialog):
            self.assertEqual(dialog.mode.currentData(),'full')
            dialog.mode.setCurrentIndex(dialog.mode.findData('partial'))
            dialog.angle.setText('-85')
            dialog.accept()
            self.assertIsNotNone(dialog.candidate,dialog.message.text())
            return dialog.result()

        with patch.object(RevolveSurfaceDialog,'exec',edit):
            self.assertTrue(owner.open_revolve_surface(edit_id=step.id))
        changed=manager.parametric_graph
        self.assertTrue(changed.feature_step(step.id).parameters[SPLINE_SURFACE_REVOLVE])
        self.assertGreater(changed.results[step.id].face.center().Z,0.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),built.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())

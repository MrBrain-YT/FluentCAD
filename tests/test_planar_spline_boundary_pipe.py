"""Only live witnessed nearest spline curves may drive the native Bézier Pipe."""
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.bezier_pipe_certificate import certified_bezier_pipe_radius
from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import (
    NATIVE_BEZIER_PIPE_PATH,native_bezier_section_candidates,pipe_input_edges,section_pipe_paths,
)
from UI.model.sketch_planar_spline_boundary_path import PLANAR_SPLINE_BOUNDARY_ARCHIVE,PLANAR_SPLINE_BOUNDARY_PIPE_ARCHIVE
from UI.model.snapshot import load_snapshot,save_snapshot
from test_planar_spline_boundary_path_links import design,projection


def with_link():
    graph,source,receiver,seed,target,params=design()
    link,geometry,_=projection(graph,source,target)
    graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
    name,edge=geometry.edges[0]
    return graph,source,receiver,seed,target,params,name,edge


class PlanarSplineBoundaryPipeTest(TestCase):
    def assert_pipe(self,graph,pipe,reference,diameter):
        actual,=pipe_input_edges(pipe.parameters,graph.results,graph.body_names)
        self.assertEqual(actual.geom_type,cad.GeomType.BEZIER)
        for t in (0.,.19,.67,1.):
            self.assertLess((reference.position_at(t)-actual.position_at(t)).length,2.e-7)
        tube=graph.results[pipe.id].solids()[-1]
        self.assertTrue(tube.is_valid)
        self.assertAlmostEqual(tube.volume,math.pi*(diameter*.5)**2*actual.length,places=7)

    def test_exact_native_tube_reopens_recomputes_blocks_on_lost_path_and_recovers(self):
        graph,source,receiver,_,target,params,name,edge=with_link()
        pick=(receiver.id,'derived:'+name)
        sketch=graph.results[receiver.id]
        choices=native_bezier_section_candidates(receiver.id,sketch)
        self.assertEqual(set(choices),{pick})
        self.assertEqual(sketch.live_planar_spline_boundaries,{name})
        self.assertEqual(section_pipe_paths(receiver.id,sketch,choices),((pick,),))
        radius=certified_bezier_pipe_radius(edge)
        diameter=min(.08,radius*.5)
        self.assertGreater(diameter,.001)
        pipe=Feature.create('Трубка по точной ближайшей кривой','pipe',
                            {NATIVE_BEZIER_PIPE_PATH:True,'path':[list(pick)],'size':diameter},receiver.id)
        built=graph.inserting(len(graph.features),(pipe,))
        self.assert_pipe(built,pipe,edge,diameter)
        updated={**params,'points':{'a':[-.9,5.7],'b':[.8,5.7]}}
        built.edit(source.id,parameters=updated)
        built.edit(target.id,parameters={'translation':[0.,0.,.6]})
        moved=dict(built.results[receiver.id].linked_edges)[name]
        self.assert_pipe(built,pipe,moved,diameter)
        body_ids=built.body_names[pipe.id]
        with TemporaryDirectory() as work:
            snapshot=Path(work)/'Труба по ближайшей кривой.fcad'
            save_snapshot(snapshot,built.latest_solid,[],[],feature_graph=built)
            opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
            self.assert_pipe(opened,pipe,moved,diameter)
            self.assertEqual(opened.body_names[pipe.id],body_ids)
            with ZipFile(snapshot) as zipped:
                data={path:zipped.read(path) for path in zipped.namelist()}
            manifest=json.loads(data['manifest.json'])
            self.assertEqual(manifest['version'],PLANAR_SPLINE_BOUNDARY_PIPE_ARCHIVE)
            data['manifest.json']=json.dumps({**manifest,'version':PLANAR_SPLINE_BOUNDARY_ARCHIVE})
            older=Path(work)/'Старый заголовок.fcad'
            with ZipFile(older,'w') as archive:
                for path,value in data.items(): archive.writestr(path,value)
            with self.assertRaisesRegex(ValueError,'projection archive data'):
                load_snapshot(older,include_feature_graph=True)
        built.edit(source.id,parameters={**params,'points':{'a':[-1.,1.4],'b':[1.,1.4]}})
        self.assertTrue(lost_projections(built,receiver.id))
        self.assertEqual(dict(built.results[receiver.id].linked_edges)[name].geom_type,cad.GeomType.BEZIER)
        self.assertFalse(built.results[receiver.id].live_planar_spline_boundaries)
        self.assertFalse(native_bezier_section_candidates(receiver.id,built.results[receiver.id]))
        self.assertIn(pipe.id,built.blocked)
        self.assertNotIn(pipe.id,built.results)
        built.edit(source.id,parameters=updated)
        self.assertFalse(lost_projections(built,receiver.id))
        self.assert_pipe(built,pipe,moved,diameter)
        self.assertEqual(built.body_names[pipe.id],body_ids)

    def test_ordinary_or_detached_bezier_with_same_curve_name_is_not_a_live_native_path(self):
        from UI.model.sketch_lost_projections import detach_sketch_links
        from dataclasses import replace

        graph,_,receiver,_,_,_,name,edge=with_link()
        verified=graph.results[receiver.id]
        self.assertIn((receiver.id,'derived:'+name),native_bezier_section_candidates(receiver.id,verified))
        without_marker=replace(verified,live_planar_spline_boundaries=frozenset())
        self.assertFalse(native_bezier_section_candidates(receiver.id,without_marker))
        detached=detach_sketch_links(graph,receiver.id,(name.split(':')[0],))
        result=detached.results[receiver.id]
        self.assertIn(name,dict(result.detached_edges))
        self.assertFalse(result.live_planar_spline_boundaries)
        self.assertFalse(native_bezier_section_candidates(receiver.id,result))


class NativePlanarSplineBoundaryPipeDialogTest(TestCase):
    def test_russian_pipe_chooser_reviews_witnessed_nearest_curve_cancel_apply_and_reopen(self):
        from PySide6 import QtCore,QtTest,QtWidgets
        from UI.main.pipe_dialog import PipeDialog
        from UI.main.shell_language import ShellLanguage
        import test_sketch_scene_constraints as viewport_fixture

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,_,receiver,_,_,_,name,edge=with_link()
        pick=(receiver.id,'derived:'+name)
        diameter=min(.08,certified_bezier_pipe_radius(edge)*.5)
        manager,_=viewport_fixture.SketchSceneConstraintsTest.viewport(self,receiver,graph)
        manager.sketch_editing=False
        manager.history_edit_id=None
        owner=type('Host',(),{'window':QtWidgets.QWidget()})()
        self.addCleanup(owner.window.deleteLater)
        lang=ShellLanguage(owner)
        lang.locale='Russian'
        before=graph.to_data()
        for accept in (False,True):
            dialog=PipeDialog(manager,owner.window,translate=lang.text)
            self.addCleanup(viewport_fixture.dispose_viewport_test_widget,dialog)
            dialog.show()
            dialog.sketch.setCurrentIndex(dialog.sketch.findData(receiver.id))
            self.assertIn(pick,dialog.native_splines)
            index=dialog.section_path.findData([list(pick)])
            self.assertGreaterEqual(index,1)
            dialog.section_path.setCurrentIndex(index)
            self.assertIn('ветвь Безье',dialog.section_path.currentText())
            dialog.size.setValue(diameter)
            dialog.percent.setValue(100.)
            dialog.refresh()
            self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
            self.assertIsNotNone(dialog.preview)
            self.assertFalse(dialog.expand_tangent.isEnabled())
            self.assertTrue(dialog.feature.parameters[NATIVE_BEZIER_PIPE_PATH])
            self.assertEqual(dialog.feature.parameters['path'],[list(pick)])
            self.assertEqual(graph.to_data(),before)
            if accept:
                QtTest.QTest.mouseClick(dialog.ok,QtCore.Qt.LeftButton)
                self.assertEqual(dialog.result(),QtWidgets.QDialog.Accepted)
                applied,feature=dialog.candidate,dialog.feature
            else:
                QtTest.QTest.keyClick(dialog,QtCore.Qt.Key_Escape)
                self.assertEqual(dialog.result(),QtWidgets.QDialog.Rejected)
                self.assertEqual(graph.to_data(),before)
        manager.install_parametric_graph(applied)
        editor=PipeDialog(manager,owner.window,editing=feature,translate=lang.text)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget,editor)
        editor.refresh()
        self.assertTrue(editor.ok.isEnabled(),editor.message.text())
        self.assertEqual(editor.feature,feature)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),before)

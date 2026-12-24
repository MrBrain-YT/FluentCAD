"""One exact faceted solid per closed and strictly separated source island."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch
from uuid import uuid4

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.model.document_mesh import MeshBody,TriangleGeometry
from UI.model.document_mesh_faceted import (
    MAX_FACETED_SHELLS,_axis_clearance,_partition_closed_faceted_shells,_shell_separation_witnesses,
    convert_faceted_mesh,convert_separate_faceted_shells,
)
from UI.model.document_mesh_tessellate import tessellate_solid_groups
from test_document_mesh_faceted import _FACES,_POINTS,mesh


def joined(*members,explode=False):
    points=[]
    faces=[]
    start=0
    for xyz,triangles in members:
        if explode:
            xyz=xyz[triangles].reshape(-1,3)
            triangles=np.arange(len(xyz)).reshape(-1,3)
        points.append(xyz)
        faces.append(triangles+start)
        start+=len(xyz)
    return TriangleGeometry(np.vstack(points).astype('<f8').tobytes(),np.vstack(faces).astype('<u4').tobytes())


def boxes():
    left,_=tessellate_solid_groups(cad.Box(2.,3.,4.).moved(cad.Location((-12.,6.,2.))),0,'standard')
    right,_=tessellate_solid_groups(cad.Box(3.,4.,5.).moved(cad.Location((14.,2.,-3.))),0,'standard')
    return joined((left.points,left.faces),(right.points,right.faces[:,::-1]),explode=True)


class MeshFacetedSeparateShellsTest(unittest.TestCase):
    def test_two_watertight_shells_keep_every_facet_and_native_volume_with_exact_stl_welding(self):
        source=boxes()
        saved=source.pack()
        with self.assertRaisesRegex(ValueError,'one connected shell'):
            convert_faceted_mesh(source)
        result=convert_separate_faceted_shells(source)
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.solids()),2)
        self.assertEqual(len(result.faces()),24)
        first,second=sorted(result.solids(),key=lambda value:value.center().X)
        self.assertTrue(all(face.geom_type==cad.GeomType.PLANE for face in result.faces()))
        for body,volume,center in ((first,24.,(-12.,6.,2.)),(second,60.,(14.,2.,-3.))):
            self.assertTrue(body.is_valid)
            self.assertEqual((len(body.faces()),len(body.edges()),len(body.vertices())),(12,18,8))
            self.assertAlmostEqual(body.volume,volume)
            np.testing.assert_allclose(tuple(body.center()),center,rtol=0.,atol=1.e-10)
        self.assertEqual(source.pack(),saved)

    def test_touches_overlaps_nested_and_small_uncertain_gaps_are_not_accepted(self):
        # Distinct shells can share a point or occupy overlapping bounding
        # boxes even if the sound shapes do not physically overlap.
        for points in (_POINTS+(2.,0.,0.), _POINTS+(.4,.4,.4),
                       .1*_POINTS+(.15,.16,.13), _POINTS+(2.+1.e-8,0.,0.)):
            geometry=joined((_POINTS,_FACES),(points,_FACES))
            with self.subTest(points=points.tolist()),self.assertRaisesRegex(ValueError,'prove clearance'):
                convert_separate_faceted_shells(geometry)
        opened=joined((_POINTS,_FACES),(_POINTS+10.,_FACES[:-1]),(_POINTS-10.,_FACES))
        with self.assertRaisesRegex(ValueError,'watertight'):
            convert_separate_faceted_shells(opened)

    def test_oblique_clearance_proof_for_rotated_boxes_with_actually_overlapping_aabbs(self):
        rotation=cad.Rotation(0,0,45)
        first,_=tessellate_solid_groups(cad.Box(9.,2.,3.).moved(rotation),0,'standard')
        sideways=np.array((-1.,1.,0.))/np.sqrt(2.)
        shift=sideways*2.35
        second=first.points+shift
        pair=joined((first.points,first.faces),(second,first.faces),explode=True)
        self.assertTrue(np.all(first.points.max(axis=0)>second.min(axis=0)))
        self.assertTrue(np.all(second.max(axis=0)>first.points.min(axis=0)))
        shell1,shell2=_partition_closed_faceted_shells(pair,lambda:False)
        self.assertTrue(np.all(_axis_clearance(shell2.points,shell1.points,np.eye(3))<=0.))
        only,=_shell_separation_witnesses((shell1,shell2),lambda:False)
        i,j,axis=only
        self.assertEqual((i,j),(1,0))
        self.assertAlmostEqual(abs(float(axis@sideways)),1.,places=12)
        self.assertGreater(_axis_clearance(shell2.points,shell1.points,axis[None,:])[0],.34999)
        native=convert_separate_faceted_shells(pair)
        solids=native.solids()
        self.assertEqual(len(solids),2)
        triangle=first.points[first.faces]-first.points[0]
        triangles_volume=abs(float(np.einsum('ij,ij->',
            triangle[:,0],np.cross(triangle[:,1],triangle[:,2])))/6.)
        self.assertAlmostEqual(triangles_volume,54.,places=5)
        np.testing.assert_allclose([solid.volume for solid in solids],
                                   (triangles_volume,triangles_volume),rtol=0.,atol=1.e-9)
        self.assertAlmostEqual(float(np.linalg.norm(np.subtract(tuple(solids[0].center()),tuple(solids[1].center())))),2.35)
        self.assertEqual(len(native.faces()),24)

    def test_extremely_small_oblique_gap_does_not_pass_numerical_clearance(self):
        first,_=tessellate_solid_groups(cad.Box(9.,2.,3.).moved(cad.Rotation(0,0,45)),0,'standard')
        normal=np.array((-1.,1.,0.))/np.sqrt(2.)
        offset=normal*(2.+1.e-8)
        pair=joined((first.points,first.faces),(first.points+offset,first.faces))
        with self.assertRaisesRegex(ValueError,'prove clearance'):
            convert_separate_faceted_shells(pair)
        shell1,shell2=_partition_closed_faceted_shells(pair,lambda:False)
        checks=iter((False,True))
        self.assertIsNone(_shell_separation_witnesses((shell1,shell2),lambda:next(checks)))

    def test_rejects_excess_shells_inconsistent_winding_and_no_graph_change_on_cancellation(self):
        many=joined(*[(_POINTS+(10.*index,0.,0.),_FACES) for index in range(MAX_FACETED_SHELLS+1)])
        with self.assertRaisesRegex(ValueError,'up to 16'):
            convert_separate_faceted_shells(many)
        wrong=_FACES.copy()
        wrong[0]=wrong[0,::-1]
        with self.assertRaisesRegex(ValueError,'consistent face orientation'):
            convert_separate_faceted_shells(joined((_POINTS,_FACES),(_POINTS+10.,wrong)))
        many_faces=mesh(_POINTS,np.repeat(_FACES,301,axis=0))
        with self.assertRaisesRegex(ValueError,'1200'):
            convert_separate_faceted_shells(many_faces)
        single=convert_faceted_mesh(mesh())
        geometry,_=tessellate_solid_groups(cad.Box(2.,3.,4.),0,'standard')
        with self.assertRaisesRegex(ValueError,'at least two'):
            convert_separate_faceted_shells(geometry)
        pair=boxes()
        self.assertIsNone(_partition_closed_faceted_shells(pair,lambda:True))
        self.assertIsNone(convert_separate_faceted_shells(pair,cancelled=lambda:True))
        module='UI.model.document_mesh_faceted'
        with patch(module+'.convert_faceted_mesh',side_effect=(single,None)) as convert:
            self.assertIsNone(convert_separate_faceted_shells(pair))
            self.assertEqual(convert.call_count,2)

    def test_ribbon_mode_is_explicit_and_appends_one_history_step_and_round_trips(self):
        from UI.main.content import LayoutManager
        from UI.main.mesh_ribbon import create_mesh_tab
        from UI.main.mesh_scene import MeshScene
        from UI.main.model_browser import ModelBrowser
        from UI.main.ribbon_group import RibbonGroup
        from UI.model.ActionManager import ActionManager
        from UI.model.feature_graph import Feature,FeatureGraph
        from UI.model.snapshot import load_snapshot,save_snapshot

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter=pv.Plotter(off_screen=True,window_size=(410,310))
        self.addCleanup(owner.plotter.close)
        manager=owner.action_manager=ActionManager(owner.plotter)
        owner.mesh_scene=MeshScene(owner.plotter)
        owner.model_browser=ModelBrowser(owner.window)
        owner.command_actions={}
        owner.report_status=Mock()
        stock=Feature.create('Stock','primitive',{'type':'box','dimensions':[2.,2.,2.],'position':[38.,0.,0.]})
        graph=FeatureGraph([stock])
        manager.install_parametric_graph(graph,record=False)
        source=MeshBody(uuid4().hex,'Two linked islands',boxes())
        owner.mesh_scene.install((source,))
        owner.model_browser.set_mesh_rows(owner.document_meshes())
        ribbon=create_mesh_tab(owner)
        self.addCleanup(ribbon.close)
        convert=next(group.buttons['mesh_convert_faceted'] for group in ribbon.findChildren(RibbonGroup)
                     if 'mesh_convert_faceted' in group.buttons)
        actor=owner.mesh_scene.actors[source.identity]
        before=owner.mesh_scene.meshes

        def configure(dialog):
            choice=dialog.checkBox()
            self.assertEqual(choice.objectName(),'meshFacetedSeparateShells')
            self.assertTrue(choice.isEnabled())
            self.assertFalse(choice.isChecked())
            choice.setChecked(True)
            return QtWidgets.QMessageBox.Ok

        with patch.object(QtWidgets.QMessageBox,'exec',return_value=QtWidgets.QMessageBox.Cancel):
            convert.click()
            self.assertIs(manager.parametric_graph,graph)
        with patch.object(QtWidgets.QMessageBox,'exec',configure),patch.object(
                owner.mesh_commands,'run_mesh_task',side_effect=lambda _t,_message,fn:fn(lambda:True)):
            convert.click()
            self.assertIs(manager.parametric_graph,graph)
        with patch.object(QtWidgets.QMessageBox,'exec',configure),patch.object(
                owner.mesh_commands,'run_mesh_task',side_effect=lambda _t,_message,fn:fn(lambda:False)):
            convert.click()
        self.assertIn('Faceted solids added: 2',owner.report_status.call_args.args[0])
        self.assertIs(owner.mesh_scene.meshes,before)
        self.assertIs(owner.mesh_scene.actors[source.identity],actor)
        after=manager.parametric_graph
        self.assertEqual(len(after.features),len(graph.features)+1)
        self.assertEqual(after.features[-1].kind,'frozen_body')
        self.assertEqual(sorted(len(solid.faces()) for solid in manager.current_part.solids()),[6,12,12])
        np.testing.assert_allclose(sorted(solid.volume for solid in manager.current_part.solids()),[8.,24.,60.])
        with TemporaryDirectory() as work:
            target=Path(work)/'SeparateFacetedShells.fcad'
            save_snapshot(target,manager.current_part,[],[],feature_graph=after,meshes=before)
            solids,_,_,reopened,meshes=load_snapshot(target,include_feature_graph=True,include_meshes=True)
            self.assertEqual(len(solids.solids()),3)
            self.assertEqual(reopened.to_data(),after.to_data())
            self.assertEqual(meshes,before)
        manager.undo_solid()
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
        self.assertEqual(len(manager.current_part.solids()),1)
        self.assertIs(owner.mesh_scene.meshes,before)
        app.processEvents()

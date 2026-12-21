"""Cone Along Vector keeps an exact first-forward arc or native conic."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from PySide6 import QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep,_frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.model.cone_line_projection import CONE_VECTOR_SPLIT,CONE_VECTOR_SPLIT_VERSION,project_line_along_vector_to_cone
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot,save_snapshot

from UI.model.split_face_projected_edges import EXACT_SPLIT_PROJECTION


def cone(from_angle=None,to_angle=None):
    if from_angle is None:
        return cad.Solid.make_cone(8.,4.,12.)
    start=math.radians(from_angle)
    frame=cad.Plane(origin=(0.,0.,0.),x_dir=(math.cos(start),math.sin(start),0.))
    return cad.Solid.make_cone(8.,4.,12.,frame,angle=to_angle-from_angle)


def side(solid):
    return next(f for f in solid.faces() if f.geom_type==cad.GeomType.CONE)


def line(a,b):
    return cad.Edge.make_line(a,b)


def across_coords(radius=6.):
    return (radius*math.sin(math.radians(160.)),radius*math.sin(math.radians(120.)))


def setup_graph():
    root=_frozen(cone(120.,160.))
    plane=Feature.create('Source at cone altitude','datum_plane',{'origin':[0.,0.,6.]})
    a,b=across_coords()
    sketch=Feature.create('Straight cone cutter','planar_sketch',
                          {'points':{'a':[-12.,a],'b':[-12.,b]},
                           'entities':[{'type':'line','points':['a','b']}]},plane.id)
    return FeatureGraph([root,plane,sketch]),root,sketch


class ConeLineProjectionTest(unittest.TestCase):
    def test_exact_circle_and_oriented_elliptical_transverse_sections(self):
        body=cone()
        face=side(body)
        before=_brep(body)
        horizontal=line((-12.,-2.,6.),(-12.,2.,6.))
        flat=project_line_along_vector_to_cone(horizontal,face,(1.,0.,0.))
        self.assertEqual(flat.geom_type,cad.GeomType.CIRCLE)
        self.assertAlmostEqual(flat.radius,6.)
        self.assertAlmostEqual(flat.position_at(0.).X,-math.sqrt(32.))
        self.assertAlmostEqual(flat.position_at(1.).Y,2.)
        diagonal=line((-12.,-2.,2.),(-12.,2.,10.))
        oval=project_line_along_vector_to_cone(diagonal,face,(1.,0.,0.))
        self.assertEqual(oval.geom_type,cad.GeomType.ELLIPSE)
        for t,z in ((0.,2.),(1.,10.)):
            point=oval.position_at(t)
            self.assertAlmostEqual(point.Z,z)
            self.assertAlmostEqual(math.hypot(point.X,point.Y),8.-z/3.)
        reverse=project_line_along_vector_to_cone(diagonal.reversed(),face,(1.,0.,0.))
        self.assertLess((reverse.position_at(0.)-oval.position_at(1.)).length,1.e-6)
        self.assertEqual(_brep(body),before)

    def test_axial_hyperbola_and_inside_exit_keep_the_native_side(self):
        face=side(cone())
        edge=line((-4.5,-3.,-5.),(-4.5,3.,-5.))
        capture=project_line_along_vector_to_cone(edge,face,(0.,0.,1.))
        self.assertEqual(capture.geom_type,cad.GeomType.HYPERBOLA)
        self.assertAlmostEqual(capture.position_at(0.).Z,3.*(8.-math.hypot(4.5,3.)))
        self.assertAlmostEqual(capture.position_at(.5).Z,3.*(8.-4.5),places=6)
        inside=line((0.,-2.,6.),(0.,2.,6.))
        exit_curve=project_line_along_vector_to_cone(inside,face,(1.,0.,0.))
        self.assertGreater(exit_curve.position_at(.5).X,0.)

    def test_oblique_integral_hits_and_rejects_near_tangent_interior(self):
        for frame in (cad.Plane.XY,cad.Plane(origin=(17.,2.,-3.),x_dir=(0.,1.,0.),z_dir=(1.,0.,0.))):
            face=side(cad.Solid.make_cone(8.,4.,12.,frame))
            a=cad.Vector(-12.,-2.,3.)
            b=cad.Vector(-12.,2.,7.)
            normal=cad.Vector(1.,.05,.4)
            world=frame.from_local_coords(normal)-frame.origin
            source=line(frame.from_local_coords(a),frame.from_local_coords(b))
            cut=project_line_along_vector_to_cone(source,face,world)
            self.assertEqual(cut.geom_type,cad.GeomType.ELLIPSE)
            axis=(b-a)-normal*((b-a).dot(normal)/normal.dot(normal))
            for fraction in (0.,.07,.2,.4,.55,.72,.91,1.):
                point=frame.to_local_coords(cut.position_at(fraction))
                t=(point-a).dot(axis)/axis.dot(axis)
                origin=a+(b-a)*t
                delta=point-origin
                self.assertGreaterEqual(delta.dot(normal),0.)
                self.assertLess(delta.cross(normal).length,1.e-6)
                self.assertAlmostEqual(math.hypot(point.X,point.Y),8.-point.Z/3.,places=7)

    def test_crossed_trim_tangent_axis_and_ray_branch_switch_reject(self):
        face=side(cone())
        cases=[
            (line((-12.,-2.,1.),(-12.,2.,13.)),(1.,0.,0.),'end trims'),
            (line((-12.,-2.,6.),(-12.,6.,6.)),(1.,0.,0.),'grazes'),
            (line((-12.,-2.,6.),(0.,2.,6.)),(1.,0.,0.),'changes branch'),
            (line((-6.,0.,-5.),(6.,0.,-5.)),(0.,0.,1.),'axis|apex'),
            (line((-6.,-3.,-5.),(-6.,3.,-5.)),(1.,0.,3.),'too close to a cone generator'),
        ]
        for edge,vector,error in cases:
            with self.subTest(error=error),self.assertRaisesRegex(ValueError,error):
                project_line_along_vector_to_cone(edge,face,vector)
        with self.assertRaisesRegex(ValueError,'selected cone sector'):
            project_line_along_vector_to_cone(line((-12.,-2.,6.),(-12.,4.,6.)),side(cone(120.,160.)),(1.,0.,0.))

    def test_transverse_conic_reaches_both_native_sector_boundaries(self):
        # A regular cone sector has non-axis end edges. The exact circle
        # reaches both boundaries and therefore genuinely partitions its face.
        original=cone(120.,160.)
        a,b=across_coords()
        tool=line((-12.,a,6.),(-12.,b,6.))
        result=project_line_along_vector_to_cone(tool,side(original),(1.,0.,0.))
        self.assertAlmostEqual(result.length,6.*math.radians(40.),places=6)
        self.assertEqual(result.geom_type,cad.GeomType.CIRCLE)
        mirrored=project_line_along_vector_to_cone(tool.reversed(),side(original),(1.,0.,0.))
        self.assertLess((result.position_at(1.)-mirrored.position_at(0.)).length,1.e-6)

    def test_snapshot_replays_exact_cone_split_with_no_solid_volume_change(self):
        graph,root,sketch=setup_graph()
        source=graph.latest_solid
        target=next(i for i,f in enumerate(source.faces()) if f.geom_type==cad.GeomType.CONE)
        ref=make_reference(root.id,source,'face',target,graph.body_names[root.id],body_frame=True)
        args={'faces':[{'kind':'face','reference':ref}],'tools':[{'kind':'sketch','feature_id':sketch.id}],
              'split_projection':'vector','split_axis':{'kind':'world','axis':'X'},
              EXACT_SPLIT_PROJECTION:True,CONE_VECTOR_SPLIT:True}
        feature=Feature.create('Exact cone conic seam','split_face',args,root.id)
        built=graph.inserting(len(graph.features),[feature])
        self.assertAlmostEqual(built.latest_solid.volume,source.volume,places=6)
        self.assertEqual(len(built.latest_solid.faces()),len(source.faces())+1)
        with TemporaryDirectory() as work:
            path=Path(work)/'Cone Along Vector.fcad'
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            with zipfile.ZipFile(path) as archive:
                files={name:archive.read(name) for name in archive.namelist()}
            manifest=json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'],CONE_VECTOR_SPLIT_VERSION)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(len(restored.latest_solid.faces()),len(source.faces())+1)
            manifest['version']-=1
            files['manifest.json']=json.dumps(manifest)
            with zipfile.ZipFile(path,'w') as archive:
                for name,value in files.items():
                    archive.writestr(name,value)
            with self.assertRaisesRegex(ValueError,'exact cone line Split Face archive'):
                load_snapshot(path,include_feature_graph=True)


class ConeVectorViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def close_owned(self,dialog):
        if dialog is not None and isValid(dialog) and self.owner.active_operation_dialog is dialog:
            dialog.reject()
        if dialog is not None:
            dispose_viewport_test_widget(dialog)

    def test_native_split_face_exact_toggle_previews_and_reopens(self):
        graph,_,sketch=setup_graph()
        owner,manager=self.owner,self.owner.action_manager
        manager.install_parametric_graph(graph,reset_history=True)
        original=manager.current_part
        manager.selected_face_ids={i for i,f in enumerate(original.faces()) if f.geom_type==cad.GeomType.CONE}
        panel=owner.open_split_face_command()
        self.addCleanup(self.close_owned,panel)
        panel.tool_kind.setCurrentIndex(panel.tool_kind.findData('sketch'))
        panel.tool_choices.setCurrentIndex(panel.tool_choices.findData({'kind':'sketch','feature_id':sketch.id}))
        panel.projection.setCurrentIndex(panel.projection.findData('vector'))
        panel.exact_projected.setChecked(True)
        self.assertIsNone(panel.result_shape)
        panel.cone_lines.setChecked(True)
        self.assertIsNotNone(panel.result_shape,panel.message.text())
        self.assertEqual(len(panel.result_shape.faces()),len(original.faces())+1)
        self.assertIs(manager.current_part,original)
        panel.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        step=manager.parametric_graph.features[-1]
        owner.edit_split_face(step.id)
        editor=owner.active_operation_dialog
        self.addCleanup(self.close_owned,editor)
        self.assertTrue(editor.cone_lines.isChecked())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())


class ConeIntervalProofTest(unittest.TestCase):
    def test_exact_events_include_an_interior_nonmonotonic_crossing(self):
        from UI.model.cone_line_projection import Affine,Quadratic,Radical

        # The two endpoints are inside a trim, but the center crosses it.
        q=Quadratic(.5,2.,-2.)
        section=Radical(Affine(-.9,0.),1.,q)
        low,high=section.extrema()
        self.assertLess(low,0.)
        self.assertGreater(high,0.)
        left,right=section.event_roots(1.e-9)
        self.assertAlmostEqual(left+right,1.,places=8)
        self.assertAlmostEqual(section(left),0.,places=8)
        self.assertAlmostEqual(section(right),0.,places=8)
        self.assertGreater(section(.5),0.)
        self.assertLess(section(0.),0.)
        # Squaring also supplies the candidates to the opposite root,
        # but none belongs to the physically selected negative radical.
        other=Radical(Affine(-.9,0.),-1.,q)
        self.assertEqual(other.event_roots(1.e-9),())

    def test_wide_sector_exclusion_detects_only_the_missing_azimuth_wedge(self):
        from UI.model.cone_line_projection import Affine,Radical,Quadratic,_trim_state
        from UI.model.round_surface_support import support_of

        body=cone(25.,335.)
        support=support_of(side(body))
        q=Quadratic(1.,0.,0.)
        travel=Radical(Affine(1.,0.),0.,q)
        # In a 310-degree sector one signed halfplane is enough. Here
        # a moving line at positive X spans a missing small arc at Y=0,
        # although both finite endpoints are eligible.
        x=Affine(6.,0.)
        y=Affine.from_ends(-5.,5.)
        z=Affine(6.,0.)
        all_covered,any_covered=_trim_state((x,y,z),(0.,0.,0.),travel,support,
                                           math.radians(25.),math.radians(335.),False,1.e-7)
        self.assertFalse(all_covered)
        self.assertTrue(any_covered)
        # Negative X is uniformly in the wide sector.
        yes,any_yes=_trim_state((Affine(-6.,0.),y,z),(0.,0.,0.),travel,support,
                                 math.radians(25.),math.radians(335.),False,1.e-7)
        self.assertTrue(yes and any_yes)

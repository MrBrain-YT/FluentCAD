"""Real constant chord sections along elliptic and polynomial extruded edges."""
from dataclasses import replace
import math
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile
import json

import build123d as cad
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet

from UI.model.native_chord_fillet import (
    NATIVE_CHORD,NATIVE_CHORD_ARCHIVE,native_chord_rim,verify_native_chord,
)
from UI.model.surface_operations import fillet_edge_groups
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot,save_snapshot
from test_native_curve_radius_law import stock,locate
from test_sheet_base_flange import archive_version


def supports_for(body,edge):
    return [face for face in body.faces() if any(item.is_same(edge) for item in face.edges())]


class NativeChordGeometryTest(unittest.TestCase):
    def test_exact_constant_chord_on_exterior_and_interior_extruded_rims(self):
        for mode in ('ellipse','polynomial'):
            for interior in ((False,True) if mode=='ellipse' else (False,)):
                with self.subTest(mode=mode,interior=interior):
                    source=stock(mode)
                    if interior:
                        box=cad.Solid.make_box(30.,25.,10.,cad.Plane((-15.,-10.,0.)))
                        source=box.cut(source).solids()[0]
                    i=locate(source,mode)
                    shape_edge=source.edges()[i]
                    chord=math.sqrt(2.)*.55
                    rim=native_chord_rim(source,shape_edge,supports_for(source,shape_edge),chord)
                    self.assertAlmostEqual(rim.radius,.55,places=7)
                    result=fillet_edge_groups(source,[((i,),chord,None,(),True,True,False,'native')])
                    self.assertTrue(result.is_valid)
                    self.assertEqual(len(result.solids()),1)
                    self.assertLess(result.volume,source.volume)
                    # Independently build a constant radius fillet and
                    # verify its actual section endpoints/midpoints; a
                    # deliberately different requested chord must fail.
                    builder=BRepFilletAPI_MakeFillet(source.wrapped)
                    builder.Add(.55,shape_edge.wrapped)
                    builder.Build()
                    self.assertTrue(builder.IsDone())
                    built=cad.Part(cad.Compound(builder.Shape()).solids())
                    verify_native_chord(builder,built,rim)
                    with self.assertRaisesRegex(ValueError,'requested chord'):
                        verify_native_chord(builder,built,replace(rim,chord=chord*1.1))
                    self.assertAlmostEqual(result.volume,built.volume,places=5)

    def test_open_circular_sector_and_closed_ellipse_have_real_measured_chord(self):
        for shape,kind in ((cad.Solid.make_cylinder(8.,10.,angle=140),cad.GeomType.CIRCLE),
                           (cad.extrude(cad.Ellipse(10.,6.),amount=10),cad.GeomType.ELLIPSE)):
            idx=next(i for i,e in enumerate(shape.edges()) if e.geom_type==kind and abs(e.center().Z-10)<1.e-6)
            edge=shape.edges()[idx]
            rim=native_chord_rim(shape,edge,supports_for(shape,edge),1.2)
            result=fillet_edge_groups(shape,[((idx,),1.2,None,(),True,True,False,'native')])
            self.assertTrue(result.is_valid)
            self.assertLess(result.volume,shape.volume)
            self.assertAlmostEqual(rim.radius,1.2/math.sqrt(2.))
        cylinder=cad.Cylinder(5.,10.)
        idx=next(i for i,e in enumerate(cylinder.edges()) if e.geom_type==cad.GeomType.CIRCLE)
        with self.assertRaisesRegex(ValueError,'Circular Chord'):
            fillet_edge_groups(cylinder,[((idx,),1.2,None,(),True,True,False,'native')])

    def test_orthogonal_extrusion_and_curvature_clearance_are_required(self):
        source=stock('ellipse')
        i=locate(source,'ellipse')
        top=next(face for face in source.faces() if face.geom_type==cad.GeomType.PLANE and abs(face.center().Z-10.)<1.e-7)
        oblique=cad.Solid.extrude(top,cad.Vector(2.,0.,5.))
        curved=next(e for e in oblique.edges() if e.geom_type==cad.GeomType.ELLIPSE)
        with self.assertRaisesRegex(ValueError,'orthogonal extruded wall'):
            native_chord_rim(oblique,curved,supports_for(oblique,curved),.7)
        with self.assertRaisesRegex(ValueError,'curvature clearance'):
            fillet_edge_groups(source,[((i,),10.,None,(),True,True,False,'native')])
        with self.assertRaisesRegex(ValueError,'straight edges'):
            fillet_edge_groups(source,[((i,),.7,None,(),True,True,False,False)])

    def test_saved_native_chord_mode_preserves_other_body_and_archive(self):
        for mode in ('ellipse','polynomial'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as loc:
                other=cad.Solid.make_box(2,3,4,cad.Plane((30,0,0)))
                original=cad.Part([stock(mode),other])
                source=Feature.create('Stock','frozen_body',{'brep':encode_body(original)})
                base=FeatureGraph([source])
                part=base.results[source.id]
                idx=locate(part,mode)
                ref=make_reference(source.id,part,'edge',idx,base.body_names[source.id],body_frame=True)
                group={'edges':[ref],'chord_length':.7,'reviewed_edges':True,NATIVE_CHORD:True}
                feature=Feature.create('Native Chord','fillet',{'edge_groups':[group]},source.id)
                graph=base.inserting(len(base.features),[feature])
                first=graph.latest_solid
                self.assertTrue(first.solids()[1].is_same(part.solids()[1]))
                revised=graph.replacing(replace(feature,parameters={'edge_groups':[dict(group,chord_length=1.2)]}))
                self.assertLess(revised.latest_solid.volume,first.volume)
                self.assertTrue(revised.latest_solid.solids()[1].is_same(part.solids()[1]))
                path=Path(loc,'chord.fcad')
                save_snapshot(path,revised.latest_solid,[],[],feature_graph=revised)
                self.assertEqual(archive_version(path),NATIVE_CHORD_ARCHIVE)
                loaded=load_snapshot(path,include_feature_graph=True)[-1]
                self.assertEqual(loaded.to_data(),revised.to_data())
                self.assertAlmostEqual(loaded.latest_solid.volume,revised.latest_solid.volume,places=6)
                with self.assertRaises(ValueError):
                    revised.replacing(replace(feature,parameters={'edge_groups':[dict(group,**{NATIVE_CHORD:False})]}))
                with ZipFile(path) as archive:
                    contents={name:archive.read(name) for name in archive.namelist()}
                    manifest=json.loads(contents['manifest.json'])
                manifest['version']=278
                contents['manifest.json']=json.dumps(manifest)
                with ZipFile(path,'w') as archive:
                    for name,data in contents.items():archive.writestr(name,data)
                with self.assertRaisesRegex(ValueError,'archive version'):
                    load_snapshot(path,include_feature_graph=True)


class NativeChordPanelTest(unittest.TestCase):
    def test_actual_chord_dialog_persists_native_mode_and_edits_geometry(self):
        from PySide6 import QtWidgets
        import pyvista as pv
        from UI.main.extrude_dialog import SolidFeatureDialog
        from UI.model.ActionManager import ActionManager
        from UI.main.parametric_operations import commit_parametric_operation

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        manager=ActionManager(plotter)
        shape=cad.Part([stock('polynomial')])
        source=Feature.create('Polynomial stock','frozen_body',{'brep':encode_body(shape)})
        graph=FeatureGraph([source])
        manager.install_parametric_graph(graph,reset_history=True)
        index=locate(manager.current_part,'polynomial')
        window=QtWidgets.QWidget()
        self.addCleanup(window.deleteLater)
        dialog=SolidFeatureDialog(manager,'fillet_selected',window,edge_indices=[index])
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.clear_preview)
        dialog.radius_type.setCurrentIndex(dialog.radius_type.findData('chord'))
        dialog.controls['value'].setValue(1.2)
        dialog.update_preview()
        self.assertEqual(dialog.fillet_values()[0][-1],'native')
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        commit_parametric_operation(manager,dialog)
        saved=manager.parametric_graph.features[-1]
        self.assertEqual(saved.kind,'fillet')
        self.assertTrue(saved.parameters['edge_groups'][0][NATIVE_CHORD])
        self.assertAlmostEqual(saved.parameters['edge_groups'][0]['chord_length'],1.2)
        self.assertLess(manager.current_part.volume,shape.volume)
        self.assertTrue(manager.undo_solid())

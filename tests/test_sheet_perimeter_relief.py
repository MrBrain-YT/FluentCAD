"""Reviewed four corner cuts, four independent native bends, and one developed blank."""
from copy import deepcopy
from dataclasses import replace
import csv
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

import build123d as cad
import ezdxf

from UI.model.feature_graph import Feature
from UI.model.sheet_corner_relief import SHEET_CORNER_RELIEF_KIND
from UI.model.sheet_perimeter_relief import (
    CORNERS,SIDES,PERIMETER_RELIEF,PERIMETER_RELIEF_ARCHIVE,perimeter_relief_parameters,
)
from UI.model.sheet_flat_pattern import (
    SHEET_FLAT_PATTERN_KIND,export_flat_pattern_dxf,flat_pattern_input,flat_pattern_parameters,
    export_bend_table_csv,export_split_flat_pattern_dxf,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from test_sheet_base_flange import archive_version
from test_sheet_edge_flange import flat


def authored():
    corners={
        CORNERS[0]:{'shape':'round','x':2.,'y':2.},
        CORNERS[1]:{'shape':'rectangle','x':4.,'y':3.},
        CORNERS[2]:{'shape':'triangle','x':3.,'y':4.},
        CORNERS[3]:{'shape':'round','x':2.5,'y':2.5},
    }
    bends={name:{'radius':2.+i*.25,'angle':45.+10.*i,'length':4.+i,
                 'direction':'positive' if i%2==0 else 'negative'} for i,name in enumerate(SIDES)}
    return corners,bends


def feature_for(base,holes=False):
    corners,bends=authored()
    return Feature.create('Perimeter Relief',SHEET_CORNER_RELIEF_KIND,
                          perimeter_relief_parameters(corners,bends,base_cutouts=holes),base.id)


class PerimeterReliefTest(unittest.TestCase):
    def assert_native_and_developed(self,graph,base,feature,*,holes=False):
        result=graph.inserting(len(graph.features),[feature])
        solid=result.latest_solid.solids()[-1]
        source=graph.latest_solid.solids()[-1]
        self.assertTrue(solid.is_valid)
        self.assertEqual(len(result.latest_solid.solids()),len(graph.latest_solid.solids()))
        self.assertEqual(result.body_names[feature.id],graph.body_names[base.id])
        for a,b in zip(result.latest_solid.solids()[:-1],graph.latest_solid.solids()[:-1],strict=True):
            self.assertTrue(a.is_same(b))
        spec=flat_pattern_input(result,feature.id)
        self.assertEqual(spec.bend_count,4)
        blank=spec.develop(.5)
        self.assertEqual(len(blank.bend_guides),4)
        self.assertEqual(len(blank.outline_arcs),2)
        self.assertEqual(len(blank.outline),17)
        cut=math.pi*(2.**2+2.5**2)/4.+4.*3.+.5*3.*4.
        spans=(34.,13.,34.5,15.5)
        for actual,wanted in zip((math.dist(*guide.center) for guide in blank.bend_guides),spans,strict=True):
            self.assertAlmostEqual(actual,wanted,places=7)
        corners,bends=authored()
        allowances=tuple(math.radians(b['angle'])*(b['radius']+1.) for b in bends.values())
        lengths=tuple(b['length']+a for b,a in zip(bends.values(),allowances,strict=True))
        expected=source.volume/2.-cut+sum(w*e for w,e in zip(spans,lengths,strict=True))
        self.assertAlmostEqual(solid.volume,2.*expected,places=5)
        self.assertAlmostEqual(blank.area,expected,places=6)
        self.assertAlmostEqual(blank.length,40.+lengths[1]+lengths[3])
        self.assertAlmostEqual(blank.width,20.+lengths[0]+lengths[2])
        self.assertEqual(blank.allowances,allowances)
        self.assertEqual(tuple(g.direction for g in blank.bend_guides),tuple(b['direction'] for b in bends.values()))
        radii=sorted(round(f.radius,7) for f in solid.faces() if f.geom_type==cad.GeomType.CYLINDER)
        expected_radii=[2.,2.5]
        for b in bends.values():expected_radii.extend((b['radius'],b['radius']+2.))
        if holes:expected_radii.extend((1.5,2.5))
        self.assertEqual(radii,sorted(expected_radii))
        # Signed contour area: replace each concave chord by its exact
        # clockwise circular segment. Interior cutouts are intentionally
        # accounted for separately, not collapsed into the outer loop.
        outer=sum(a*d-b*c for (a,b),(c,d) in zip(blank.outline,(*blank.outline[1:],blank.outline[0]),strict=True))/2.
        for index,mid in blank.outline_arcs:
            a,b=blank.outline[index],blank.outline[(index+1)%len(blank.outline)]
            dx,dy=b[0]-a[0],b[1]-a[1]
            center=(a[0]+(dx+dy)/2.,a[1]+(dy-dx)/2.)
            radius=math.dist(center,a)
            self.assertAlmostEqual(math.dist(center,mid),radius)
            outer-=radius**2*(math.pi/2.-1.)/2.
        self.assertAlmostEqual(outer,blank.area+sum(math.pi*r*r for _,_,r in blank.holes),places=7)
        return result,spec,blank

    def test_exact_native_mixed_shapes_rotated_frame_and_neighbor_identity(self):
        for orientation in ('normal','reverse','center'):
            with self.subTest(orientation=orientation):
                graph,base=flat(orientation,rotated=True,stock_location=(-40,0,0))
                self.assert_native_and_developed(graph,base,feature_for(base))

    def test_holes_dxf_csv_and_true_round_arcs_including_last_contour_segment(self):
        graph,base=flat('reverse',rotated=True,circles=True)
        result,spec,blank=self.assert_native_and_developed(graph,base,feature_for(base,True),holes=True)
        self.assertEqual(len(blank.holes),2)
        self.assertEqual(blank.outline_arcs[-1][0],len(blank.outline)-1)
        with tempfile.TemporaryDirectory() as loc:
            cut,bend=export_split_flat_pattern_dxf(blank,Path(loc,'tray'),centerline=True,extents=True)
            model=ezdxf.readfile(cut).modelspace()
            outline=tuple(model.query('LWPOLYLINE[layer=="CUT_OUTLINE"]'))
            self.assertEqual(len(outline),1)
            self.assertTrue(outline[0].closed)
            actual_arcs={i:v[2] for i,v in enumerate(outline[0].get_points('xyb')) if abs(v[2])>1.e-9}
            self.assertEqual(set(actual_arcs),set(dict(blank.outline_arcs)))
            for bulge in actual_arcs.values():self.assertAlmostEqual(bulge,-math.tan(math.pi/8.))
            self.assertEqual(len(model.query('CIRCLE[layer=="CUT_INNER"]')),2)
            guide_file=ezdxf.readfile(bend).modelspace()
            self.assertEqual(len(guide_file.query('LINE[layer=="BEND_CENTER_UP"]')),2)
            self.assertEqual(len(guide_file.query('LINE[layer=="BEND_CENTER_DOWN"]')),2)
            self.assertEqual(len(guide_file.query('LINE[layer=="BEND_EXTENTS"]')),8)
            table=export_bend_table_csv(spec,.3,Path(loc,'tray'))
            with table.open(newline='',encoding='utf-8') as stream:rows=list(csv.DictReader(stream))
            self.assertEqual(len(rows),4)
            developed=spec.develop(.3)
            for i,(row,guide,allowance) in enumerate(zip(rows,developed.bend_guides,developed.allowances,strict=True),1):
                self.assertEqual(int(row['bend']),i)
                self.assertAlmostEqual(float(row['bend_allowance_mm']),allowance,places=8)
                for label in ('start','center','end'):
                    for name,position in zip(('a','b'),getattr(guide,label),strict=True):
                        for coord,value in zip(('x','y'),position,strict=True):
                            self.assertAlmostEqual(float(row[f'{label}_{name}_{coord}_mm']),value,places=8)

    def test_history_parameter_rebuild_and_archive(self):
        graph,base=flat()
        graph.set_parameters({**graph.parameters,'cut_x':4.,'bend_length':5.})
        corners,bends=authored()
        corners[CORNERS[1]]['x']='cut_x'
        bends[SIDES[1]]['length']='bend_length'
        feature=Feature.create('Tray',SHEET_CORNER_RELIEF_KIND,perimeter_relief_parameters(corners,bends),base.id)
        folded=graph.inserting(len(graph.features),[feature])
        step=Feature.create('Developed',SHEET_FLAT_PATTERN_KIND,flat_pattern_parameters(.5,True,True),feature.id)
        folded=folded.inserting(len(folded.features),[step])
        old=folded.results[step.id]
        folded.set_parameters({**folded.parameters,'cut_x':6.,'bend_length':9.})
        updated=folded.results[step.id]
        self.assertAlmostEqual(updated.length-old.length,4.)
        self.assertAlmostEqual(math.dist(*updated.bend_guides[0].center),32.)
        self.assertEqual(folded.latest_solid_id,feature.id)
        with tempfile.TemporaryDirectory() as loc:
            path=Path(loc,'tray.fcad')
            save_snapshot(path,folded.latest_solid,[],[],feature_graph=folded)
            self.assertEqual(archive_version(path),PERIMETER_RELIEF_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(),folded.to_data())
            self.assertEqual(loaded.results[step.id],updated)

    def test_rejects_bad_shape_invalid_span_footprint_and_cutout_without_mutation(self):
        graph,base=flat(circles=True)
        saved=graph.to_data()
        for change,regex in (
            (lambda c,b:c[CORNERS[0]].update(y=3.),'equal X and Y'),
            (lambda c,b:c[CORNERS[1]].update(x=40.),'setbacks'),
            (lambda c,b:c[CORNERS[1]].update(y=19.),'overlap or touch'),
            (lambda c,b:b[SIDES[2]].update(angle=100.),'angles from 1'),
            (lambda c,b:c[CORNERS[0]].update(shape='rectangle',x=12.,y=10.),'intersects or touches'),
        ):
            corners,bends=authored()
            change(corners,bends)
            args=perimeter_relief_parameters(corners,bends,base_cutouts=True)
            feature=Feature.create('Invalid tray',SHEET_CORNER_RELIEF_KIND,args,base.id)
            with self.subTest(regex=regex),self.assertRaisesRegex(ValueError,regex):
                graph.inserting(len(graph.features),[feature])
            self.assertEqual(graph.to_data(),saved)


class PerimeterReliefDialogTest(unittest.TestCase):
    def test_docked_panel_cancel_commit_timeline_edit_and_undo(self):
        from PySide6 import QtWidgets
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.sheet_perimeter_relief_dialog import open_sheet_perimeter_relief
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        manager=owner.action_manager=ActionManager(plotter)
        manager.document_units='cm'
        graph,base=flat()
        manager.install_parametric_graph(graph,reset_history=True)
        def drive(_,dialog,accept,editing=False):
            shape=dialog.findChild(QtWidgets.QComboBox,'perimeterCorner0Shape')
            x=dialog.findChild(QtWidgets.QLineEdit,'perimeterCorner0X')
            y=dialog.findChild(QtWidgets.QLineEdit,'perimeterCorner0Y')
            angle=dialog.findChild(QtWidgets.QLineEdit,'perimeterBend1Angle')
            direction=dialog.findChild(QtWidgets.QComboBox,'perimeterBend1Direction')
            buttons=dialog.findChild(QtWidgets.QDialogButtonBox)
            preview=next(b for b in buttons.buttons() if buttons.buttonRole(b)==QtWidgets.QDialogButtonBox.ActionRole)
            if editing:
                self.assertEqual(shape.currentData(),'round')
                self.assertEqual(float(x.text()),.3)
                self.assertFalse(y.isEnabled())
                self.assertEqual(float(angle.text()),60.)
                self.assertEqual(direction.currentData(),'negative')
                x.setText('.4')
            else:
                x.setText('.3');y.setText('.4')
                shape.setCurrentIndex(shape.findData('round'))
                self.assertFalse(y.isEnabled())
                shape.setCurrentIndex(shape.findData('triangle'))
                self.assertTrue(y.isEnabled());self.assertEqual(y.text(),'.4')
                shape.setCurrentIndex(shape.findData('round'))
                angle.setText('60')
                direction.setCurrentIndex(direction.findData('negative'))
            preview.click()
            status=dialog.findChild(QtWidgets.QLabel,'perimeterReliefStatus')
            self.assertIn('sheet-perimeter-preview',plotter.actors,status.text())
            self.assertFalse(plotter.actors['main_part'].GetVisibility())
            buttons.button(QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel).click()
            return dialog.result()
        for accept in (False,True):
            with patch('UI.main.sheet_perimeter_relief_dialog.run_viewport_tool',side_effect=lambda o,d:drive(o,d,accept)) as run_tool:
                self.assertEqual(open_sheet_perimeter_relief(owner),accept)
            self.assertNotIn('sheet-perimeter-preview',plotter.actors)
            self.assertTrue(plotter.actors['main_part'].GetVisibility())
            if not accept:self.assertIs(manager.parametric_graph,graph)
            dispose_viewport_test_widget(run_tool.call_args.args[1])
        step=manager.parametric_graph.features[-1]
        data=step.parameters[PERIMETER_RELIEF]
        self.assertEqual(float(data['corners'][CORNERS[0]]['x']),3.)
        self.assertEqual(data['corners'][CORNERS[0]]['x'],data['corners'][CORNERS[0]]['y'])
        self.assertEqual(len(manager.graph_undo),1)
        with patch('UI.main.sheet_perimeter_relief_dialog.run_viewport_tool',
                   side_effect=lambda o,d:drive(o,d,True,True)) as run_tool:
            self.assertTrue(owner.edit_feature_settings(step))
        dispose_viewport_test_widget(run_tool.call_args.args[1])
        changed=manager.parametric_graph.features[-1]
        self.assertEqual(changed.id,step.id)
        self.assertEqual(float(changed.parameters[PERIMETER_RELIEF]['corners'][CORNERS[0]]['x']),4.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-1],step)

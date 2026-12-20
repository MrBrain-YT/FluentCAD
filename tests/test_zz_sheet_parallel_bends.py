"""Analytic multi-bend sheet operations, cutout transfer and compound exports."""
from dataclasses import replace
import csv
import json
from math import pi, radians
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import ezdxf
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.panel_inputs import PanelInputs
from UI.main.sheet_flat_pattern_dialog import FlatPatternDialog
from UI.main.sheet_parallel_bend_dialog import open_parallel_bend
from UI.main.sheet_unfold_dialog import open_sheet_unfold_operation
from UI.model.ActionManager import ActionManager
from UI.model.drawing_flat_pattern import (
    FLAT_DRAWING_KIND, flat_drawing_arguments, read_flat_drawing_source,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.sheet_base_flange import BASE_FLANGE_KIND, flange_parameters
from UI.model.sheet_cross_bend_cut import (CROSS_BEND_CUT, capture_cross_bend_cut, cross_bend_cutter,
                                           resolve_cross_bend_cut)
from UI.model.sheet_flat_pattern import (
    SHEET_FLAT_PATTERN_KIND, export_bend_table_csv, export_flat_pattern_dxf, flat_pattern_input,
    export_split_flat_pattern_dxf, slot_area,
)
from UI.model.sheet_parallel_bends import (
    PARALLEL_BEND_KIND, bend_for_face, capture_strip_punch, parallel_bend_arguments, parallel_spec_from_history,
    stationary_panel_for_face, strip_fold_frame,
)
from UI.model.sheet_sketch_punch import CUT_PROFILES, CUT_SKETCH, SKETCH_CROSS_RECTANGLES
from UI.model.sheet_unfold import REFOLD_KIND, UNFOLD_HOLE_KIND, UNFOLD_KIND
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version
from test_sheet_edge_flange import flat


OPTIONS = {'k': .35, 'stationary': 1, 'selected_bends': [0, 1]}
FORM = ((2., 70., 'positive'), (3., 90., 'negative'))


def append(graph, kind, arguments, source=None):
    item = Feature.create(kind, kind, arguments, graph.latest_solid_id if source is None else source)
    return graph.inserting(len(graph.features), [item]), item


def lines_for(graph, base, stations, *, axis=0, span=(0., 20.), one_sketch=False):
    datum = graph.feature_step(base.input_id).input_id

    def endpoints(station):
        a,b = span
        if axis == 0:
            return [station, a], [station, b]
        return [a, station], [b, station]

    def create(rows):
        points, segments = {}, []
        for j, station in enumerate(rows):
            a, b = f'a{j}', f'b{j}'
            points[a],points[b] = endpoints(station)
            segments.append({'type':'line','points':[a,b],'construction':True})
        return Feature.create('Formation lines','planar_sketch',{'points':points,'entities':segments},datum)

    refs = (create(stations),) if one_sketch else tuple(create((station,)) for station in stations)
    graph = graph.inserting(len(graph.features), refs)
    rows = []
    for sketch in refs:
        for edge, _ in graph.results[sketch.id].projectable_curves:
            rows.append(dict(line_sketch=sketch.id,line_edge=edge))
    return graph, refs, rows


def parameters(rows, options=FORM, stationary=1):
    return dict(lines=[dict(**row, radius=radius, angle=angle, direction=direction)
                       for row,(radius,angle,direction) in zip(rows, options, strict=True)],
                stationary=stationary)


def fixture(*, axis=0, stations=(13.,28.), form=FORM, orientation='center', rotated=True,
            helper=(-65., -55., 30.), stock=None):
    graph, base = stock if stock is not None else flat(orientation,rotated=rotated,stock_location=helper)
    span = (0.,20.) if axis == 0 else (0.,40.)
    graph, refs, rows = lines_for(graph,base,stations,axis=axis,span=span)
    bent,bend = append(graph,PARALLEL_BEND_KIND,parameters(rows,form,stationary=min(1,len(rows))))
    if bend.id not in bent.results:
        raise AssertionError(bent.blocked)
    return graph, base, refs, bent, bend


def tracked_spec(graph,bend):
    return parallel_spec_from_history(graph.feature_step(bend.input_id),bend,graph.results,graph.values_for)


def custom_stock(*, circle=True, slot=True, rectangle=True, near=False):
    plane = Feature.create('Stock plane','datum_plane',{'origin':[4.,-5.,7.],'normal':[0.,1.,1.]})
    points = {'a':[0.,0.],'b':[40.,0.],'c':[40.,20.],'d':[0.,20.]}
    shapes = [{'type':'line','points':['a','b','c','d','a']}]
    if circle:
        points['o']=[13. if near else 5.,7.]
        shapes.append({'type':'circle','center':'o','radius':1.})
    if slot:
        points.update(sa=[19.,6.],sb=[22.,7.],sc=[19.,6.8])
        shapes.append({'type':'slot','points':['sa','sb','sc']})
    if rectangle:
        points.update(p0=[33.,12.],p1=[36.,13.],p2=[35.5,14.5],p3=[32.5,13.5])
        shapes.append({'type':'line','points':['p0','p1','p2','p3','p0']})
    sketch=Feature.create('Stock sketch','planar_sketch',{'points':points,'entities':shapes},plane.id)
    graph=FeatureGraph([plane,sketch])
    stock=graph.results[sketch.id]
    index=max(range(len(stock.profiles)),key=lambda i:stock.profiles[i].area)
    base=Feature.create('Precut blank',BASE_FLANGE_KIND,
                        flange_parameters(stock.profile_keys[index],None,{'name':'T','thickness':2.,'k_factor':.37},'normal'),
                        sketch.id)
    return graph.inserting(len(graph.features),[base]), base


def punch(graph, frame, raw):
    return append(graph,UNFOLD_HOLE_KIND,capture_strip_punch(raw,frame))


def authored_punch_sketch(graph, frame, *, wrong_plane=False, on_bend=False, upper=False):
    origin, normal = frame.drill(0.,0.,0,refold=False)
    x,_ = frame.drill(1.,0.,0,refold=False)
    y,_ = frame.drill(0.,1.,0,refold=False)
    if upper or wrong_plane:
        origin += normal * (frame.spec.thickness if upper else 3.)
    x_dir, y_dir = (x - frame.drill(0.,0.,0,refold=False)[0]).normalized(), (y - frame.drill(0.,0.,0,refold=False)[0]).normalized()
    datum = Feature.create('Cutout plane','datum_plane',dict(origin=list(origin),x_dir=list(x_dir),
                                                          normal=list(x_dir.cross(y_dir))))
    middle = frame.pattern.straight_legs[1][1] + 3.
    far = frame.pattern.straight_legs[2][1] + 4.
    start = frame.pattern.bend_guides[0].center[0][0] if on_bend else 5.
    points = {'a':[start,5.],
              'b':[middle-1.,9.], 'c':[middle+1.,9.], 'd':[middle+1.,11.], 'e':[middle-1.,11.],
              'f':[far-1.,15.], 'g':[far+1.,15.], 'h':[far-1.,15.75]}
    shapes = [{'type':'circle','center':'a','radius':1.},
              {'type':'line','points':['b','c','d','e','b']},
              {'type':'slot','points':['f','g','h']}]
    sketch = Feature.create('Saved cutouts','planar_sketch',dict(points=points,entities=shapes),datum.id)
    new = graph.inserting(len(graph.features), [datum,sketch])
    return new, sketch, {CUT_SKETCH:sketch.id,CUT_PROFILES:list(new.results[sketch.id].profile_keys)}


def bad_version(path, version):
    with ZipFile(path) as archive:
        entries = {name:archive.read(name) for name in archive.namelist()}
    manifest = json.loads(entries['manifest.json'])
    manifest['version'] = version
    entries['manifest.json'] = json.dumps(manifest)
    with ZipFile(path,'w') as archive:
        for name,value in entries.items():
            archive.writestr(name,value)


class ParallelBendKernelTest(TestCase):
    def test_exact_native_radii_volume_and_other_body_identity(self):
        for orientation in ('normal','center','reverse'):
            with self.subTest(orientation=orientation):
                base_graph,base,refs,graph,bend=fixture(orientation=orientation)
                s0,s1=graph.latest_solid.solids()
                self.assertTrue(s0.is_same(base_graph.latest_solid.solids()[0]))
                self.assertEqual(graph.body_names[bend.id],base_graph.body_names[base.id])
                self.assertEqual(feature_dependencies(bend),{base.id,*(step.id for step in refs)})
                self.assertAlmostEqual(graph.latest_solid.volume,base_graph.latest_solid.volume,places=7)
                faces=[face for face in s1.faces() if face.geom_type==cad.GeomType.CYLINDER]
                self.assertEqual(sorted(round(face.radius,7) for face in faces),[2.,3.,4.,5.])
                spec = flat_pattern_input(graph,bend.id)
                self.assertEqual(sorted(bend_for_face(spec,face) for face in faces),[0,0,1,1])

    def test_order_and_panel_thickness_on_either_stock_axis(self):
        for axis, stations in ((0,(13.,28.)),(1,(6.,14.))):
            with self.subTest(axis=axis):
                form = FORM if not axis else ((.7,65.,'negative'),(.8,35.,'positive'))
                _,_,_,graph,bend = fixture(axis=axis,stations=stations,form=form)
                spec = flat_pattern_input(graph,bend.id)
                self.assertEqual(spec.axis,axis)
                self.assertAlmostEqual(spec.width,20. if axis==0 else 40.)
                panels = []
                for face in graph.latest_solid.solids()[-1].faces():
                    try:
                        panels.append(stationary_panel_for_face(spec,face))
                    except ValueError:
                        pass
                self.assertEqual(sorted(panels),[0,0,1,1,2,2])
                developed=spec.develop(.5)
                self.assertAlmostEqual(developed.length,40. if axis==0 else 20.)

    def test_mixed_angles_and_radii_can_develop_six_separate_bends(self):
        graph,base=flat()
        form=tuple((.8+i*.15,30.+i*5.,'positive' if i%2 else 'negative') for i in range(6))
        graph,refs,rows=lines_for(graph,base,(5.,11.,17.,23.,29.,35.),one_sketch=True)
        graph,bend=append(graph,PARALLEL_BEND_KIND,parameters(rows,form,stationary=3))
        self.assertIn(bend.id,graph.results,graph.blocked)
        self.assertEqual(len(feature_dependencies(bend)),2)
        spec=tracked_spec(graph,bend)
        self.assertEqual(len(spec.develop(.3).bend_guides),6)
        self.assertAlmostEqual(graph.latest_solid.volume,1600.)
        unfolded,item=append(graph,UNFOLD_KIND,{'k':.42,'stationary':3,'selected_bends':[0,2,4]})
        curves=[face for face in unfolded.results[item.id].faces() if face.geom_type==cad.GeomType.CYLINDER]
        self.assertEqual(len(curves),6)

    def test_stations_follow_formulas_and_do_not_reorder_or_snap(self):
        base_graph,base,refs,graph,bend=fixture()
        first,second=refs
        changed=replace(first,parameters={**first.parameters,'points':{'a0':[10.,0.],'b0':[10.,20.]}})
        updated=graph.replacing(changed)
        self.assertIn(bend.id,updated.results)
        self.assertAlmostEqual(tracked_spec(updated,bend).bends[0].station,10.)
        original=graph.to_data()
        for x,message in ((28.1,'changed order'),(27.5,'overlap')):
            with self.subTest(x=x):
                bad=graph.replacing(replace(first,parameters={**first.parameters,
                                    'points':{'a0':[x,0.],'b0':[x,20.]}}))
                self.assertIn(message,bad.blocked[bend.id])
                self.assertEqual(bad.latest_solid_id,base.id)
        self.assertEqual(graph.to_data(),original)
        alias=replace(bend,parameters={**bend.parameters,'lines':[
            dict(bend.parameters['lines'][0], radius='inside', angle='bend'),bend.parameters['lines'][1]]})
        changed=graph.replacing(alias)
        values=dict(changed.parameters)
        values['bend']=55.
        changed.set_parameters(values)
        self.assertEqual(tracked_spec(changed,alias).bends[0].angle,55.)

    def test_out_of_span_nonparallel_duplicate_and_collision_fail_closed(self):
        source,base,refs,model,bend=fixture()
        second=refs[1]
        cases = (({'a0':[28.,1.],'b0':[28.,20.]},'opposite sheet edges'),
                 ({'a0':[0.,8.],'b0':[40.,8.]},'same pair'))
        for points,error in cases:
            with self.subTest(error=error):
                changed=model.replacing(replace(second,parameters={**second.parameters,'points':points}))
                self.assertIn(error,changed.blocked[bend.id])
                self.assertEqual(changed.latest_solid_id,base.id)
        with self.assertRaisesRegex(ValueError,'distinct sketch line'):
            parallel_bend_arguments(dict(stationary=0,lines=[bend.parameters['lines'][0]]*2))
        source,base=flat()
        source,_,rows=lines_for(source,base,(8.,16.,24.,32.))
        options=((.8,170.,'positive'),)*4
        bad,step=append(source,PARALLEL_BEND_KIND,parameters(rows,options,stationary=0))
        self.assertNotIn(step.id,bad.results)
        self.assertRegex(bad.blocked[step.id],'touch or overlap|constant-thickness')
        self.assertEqual(bad.latest_solid_id,base.id)

    def test_selective_unfold_keeps_actual_stationary_face_for_every_panel(self):
        _,_,_,graph,bend=fixture()
        spec=tracked_spec(graph,bend)
        for stationary in range(3):
            for selected in ([0],[1],[0,1]):
                with self.subTest(stationary=stationary,bends=selected):
                    options={**OPTIONS,'stationary':stationary,'selected_bends':selected}
                    opened,step=append(graph,UNFOLD_KIND,options)
                    self.assertIn(step.id,opened.results)
                    frame=strip_fold_frame(spec,options)
                    x=(frame.pattern.straight_legs[stationary][1]+frame.pattern.straight_legs[stationary][2])*.5
                    folded,fn=frame.drill(x,7.,stationary)
                    unfolded,un=frame.drill(x,7.,stationary,refold=False)
                    np.testing.assert_allclose(tuple(unfolded),tuple(folded),atol=1.e-8)
                    np.testing.assert_allclose(tuple(un),tuple(fn),atol=1.e-8)
                    actual=[face for face in opened.results[step.id].solids()[-1].faces()
                            if face.geom_type==cad.GeomType.CYLINDER]
                    self.assertEqual(len(actual),2*(2-len(selected)))
                    restored,refold=append(opened,REFOLD_KIND,{})
                    self.assertIs(restored.results[refold.id],graph.latest_solid)

    def test_fixed_k_lengths_and_cut_offsets_are_independent_of_held_bends(self):
        _,_,_,graph,bend=fixture()
        spec=tracked_spec(graph,bend)
        options={**OPTIONS,'selected_bends':[1]}
        opened,unfold=append(graph,UNFOLD_KIND,options)
        frame=strip_fold_frame(spec,options)
        x=frame.pattern.straight_legs[2][1]+2.5
        raw=dict(x=x,y=6.,diameter=2.)
        cut,step=punch(opened,frame,raw)
        self.assertEqual(step.parameters['developed_leg'],2)
        self.assertAlmostEqual(step.parameters['leg_offset'],2.5)
        self.assertAlmostEqual(opened.results[unfold.id].volume-cut.results[step.id].volume,2.*pi)
        closed,refold=append(cut,REFOLD_KIND,{})
        self.assertAlmostEqual(graph.latest_solid.volume-closed.results[refold.id].volume,2.*pi)
        for k in (.2,.5,.75):
            blank=flat_pattern_input(closed,refold.id).develop(k)
            self.assertAlmostEqual(blank.holes[0][0]-blank.straight_legs[2][1],2.5)
            self.assertEqual(tuple(blank.holes[0][1:]),(6.,1.))
        with self.assertRaisesRegex(ValueError,'clear of the bend'):
            capture_strip_punch({**raw,'x':frame.pattern.stations[0][1]},frame)
        with self.assertRaisesRegex(ValueError,'original straight panel'):
            append(opened,UNFOLD_HOLE_KIND,{**step.parameters,'developed_leg':0,'leg_offset':x})

    def test_stock_round_slot_and_rotated_rectangle_survive_and_match_blank(self):
        stock=custom_stock()
        _,_,_,graph,bend=fixture(stock=stock,helper=None)
        spec=tracked_spec(graph,bend)
        self.assertEqual(len(spec.base_punches),3)
        p=spec.develop(.5)
        self.assertEqual((len(p.holes),len(p.slots),len(p.rectangles)),(1,1,1))
        self.assertAlmostEqual(p.area*spec.thickness,graph.latest_solid.volume,places=6)
        self.assertAlmostEqual(graph.latest_solid.volume,stock[0].latest_solid.volume,places=6)
        opened,step=append(graph,UNFOLD_KIND,OPTIONS)
        expanded=spec.develop(OPTIONS['k'])
        self.assertAlmostEqual(expanded.area*spec.thickness,opened.results[step.id].volume,places=6)
        for k in (.13,.67):
            projected=spec.develop(k)
            for original,new,index in ((p.slots[0],projected.slots[0],1),
                                       (p.rectangles[0],projected.rectangles[0],2)):
                self.assertAlmostEqual(original[0]-p.straight_legs[index][1],
                                       new[0]-projected.straight_legs[index][1])
                np.testing.assert_allclose(original[1:],new[1:],atol=1.e-8)
        bad_source,bad_base=custom_stock(near=True)
        bad_source,_,rows=lines_for(bad_source,bad_base,(13.,28.))
        bad,feature=append(bad_source,PARALLEL_BEND_KIND,parameters(rows))
        self.assertIn('stock cutout touches a bend',bad.blocked[feature.id])
        self.assertEqual(bad.latest_solid_id,bad_base.id)

    def test_sketch_cut_group_carries_exact_profiles_across_multiple_panels(self):
        _,_,_,graph,bend=fixture()
        frame=strip_fold_frame(tracked_spec(graph,bend),OPTIONS)
        for upper in (False,True):
            with self.subTest(upper=upper):
                opened,_=append(graph,UNFOLD_KIND,OPTIONS)
                base,sketch,args=authored_punch_sketch(opened,frame,upper=upper)
                cut,step=append(base,UNFOLD_HOLE_KIND,args)
                closed,refold=append(cut,REFOLD_KIND,{})
                self.assertEqual(feature_dependencies(step),{step.input_id,sketch.id})
                v=2.*(pi+4.+slot_area(3.5,1.5))
                self.assertAlmostEqual(graph.latest_solid.volume-closed.latest_solid.volume,v,places=6)
                self.assertAlmostEqual(opened.latest_solid.volume-cut.latest_solid.volume,v,places=6)
                blank=flat_pattern_input(closed,refold.id).develop(.5)
                self.assertEqual((len(blank.holes),len(blank.rectangles),len(blank.slots)),(1,1,1))
                self.assertAlmostEqual(blank.area*2.,closed.latest_solid.solids()[-1].volume,places=6)
                changed=cut.replacing(replace(sketch,parameters={**sketch.parameters,
                            'points':{**sketch.parameters['points'],'a':[6.,5.]}}))
                closed2,last=append(changed,REFOLD_KIND,{})
                self.assertAlmostEqual(flat_pattern_input(closed2,last.id).develop(.5).holes[0][0],6.)

    def test_sketch_group_is_atomic_for_partial_nonplanar_overlap_or_bend(self):
        _,_,_,graph,bend=fixture()
        spec=tracked_spec(graph,bend)
        opened,_=append(graph,UNFOLD_KIND,OPTIONS)
        frame=strip_fold_frame(spec,OPTIONS)
        for opts,invalid in (({'wrong_plane':True},'fully unfolded sheet'),
                             ({'on_bend':True},'clear of the bend')):
            with self.subTest(opts=opts):
                model,sketch,args=authored_punch_sketch(opened,frame,**opts)
                before=model.to_data()
                with self.assertRaisesRegex(ValueError,invalid):
                    append(model,UNFOLD_HOLE_KIND,args)
                self.assertEqual(model.to_data(),before)
        model,sketch,args=authored_punch_sketch(opened,frame)
        cut,step=append(model,UNFOLD_HOLE_KIND,args)
        with self.assertRaisesRegex(ValueError,'overlaps an earlier hole'):
            append(cut,UNFOLD_HOLE_KIND,args)
        partial,step=append(graph,UNFOLD_KIND,{**OPTIONS,'selected_bends':[0]})
        partial=partial.inserting(len(partial.features),[model.feature_step(sketch.input_id),sketch])
        with self.assertRaisesRegex(ValueError,'fully unfolded sheet'):
            append(partial,UNFOLD_HOLE_KIND,args)
        with self.assertRaisesRegex(ValueError,'distinct closed cutout'):
            append(model,UNFOLD_HOLE_KIND,{**args,CUT_PROFILES:args[CUT_PROFILES]*2})

    def test_cross_bend_rectangle_has_analytic_folded_and_open_cut_volume(self):
        _,_,_,graph,bend=fixture()
        spec=tracked_spec(graph,bend)
        for enabled in ([0],[1],[0,1]):
            with self.subTest(enabled=enabled):
                options={**OPTIONS,'selected_bends':enabled}
                frame=strip_fold_frame(spec,options)
                xmin=frame.pattern.straight_legs[0][2]-1.5
                xmax=frame.pattern.straight_legs[2][1]+2.5
                args=capture_cross_bend_cut((xmin+xmax)*.5,9.,xmax-xmin,3.,frame.pattern)
                self.assertEqual(args[CROSS_BEND_CUT]['first_panel'],0)
                self.assertEqual(args[CROSS_BEND_CUT]['last_panel'],2)
                opened,unfold=append(graph,UNFOLD_KIND,options)
                cut,step=append(opened,UNFOLD_HOLE_KIND,args)
                closed,refold=append(cut,REFOLD_KIND,{})
                straight=1.5+spec.legs[1]+2.5
                held_length=sum(item.allowance(spec.thickness,OPTIONS['k'] if i in enabled else .5)
                                for i,item in enumerate(spec.bends))
                folded_length=sum(item.allowance(spec.thickness,.5) for item in spec.bends)
                self.assertAlmostEqual(opened.results[unfold.id].volume-cut.results[step.id].volume,
                                       (straight+held_length)*3.*spec.thickness,places=6)
                self.assertAlmostEqual(graph.latest_solid.volume-closed.results[refold.id].volume,
                                       (straight+folded_length)*3.*spec.thickness,places=6)
                for k in (.2,.5,.75):
                    blank=flat_pattern_input(closed,refold.id).develop(k)
                    self.assertEqual(len(blank.rectangles),1)
                    x,y,w,h,angle=blank.rectangles[0]
                    self.assertAlmostEqual(blank.straight_legs[0][2]-(x-w*.5),1.5)
                    self.assertAlmostEqual(x+w*.5-blank.straight_legs[2][1],2.5)
                    self.assertEqual((y,h,angle),(9.,3.,0.))
                formed,delta=cross_bend_cutter(frame,args,refold=True)
                self.assertTrue(formed.is_valid)
                self.assertAlmostEqual(delta,(straight+folded_length)*3.*spec.thickness)

    def test_cross_bend_rectangle_must_end_in_its_reviewed_panels_and_avoid_previous_cuts(self):
        _,_,_,graph,bend=fixture()
        spec=tracked_spec(graph,bend)
        frame=strip_fold_frame(spec,OPTIONS)
        _,lo0,hi0=frame.pattern.straight_legs[0]
        _,lo1,hi1=frame.pattern.straight_legs[1]
        x0,x1=hi0-2.,lo1+3.
        x=(x0+x1)*.5
        width=x1-x0
        with self.assertRaisesRegex(ValueError,'both long stock edges'):
            capture_cross_bend_cut(x,.5,width,3.,frame.pattern)
        with self.assertRaisesRegex(ValueError,'two straight panels'):
            capture_cross_bend_cut((lo0+hi0)*.5,6.,2.,3.,frame.pattern)
        with self.assertRaisesRegex(ValueError,'two straight panels'):
            capture_cross_bend_cut((hi0+x1)*.5,6.,x1-hi0,3.,frame.pattern)
        args=capture_cross_bend_cut(x,6.,width,3.,frame.pattern)
        bad={CROSS_BEND_CUT:{**args[CROSS_BEND_CUT],'first_offset':hi0-lo0+1.}}
        with self.assertRaisesRegex(ValueError,'no longer fits'):
            resolve_cross_bend_cut(bad,frame.pattern)
        open_graph,_=append(graph,UNFOLD_KIND,OPTIONS)
        cut,step=append(open_graph,UNFOLD_HOLE_KIND,args)
        with self.assertRaisesRegex(ValueError,'overlaps a prior cutout'):
            append(cut,UNFOLD_HOLE_KIND,args)
        self.assertIn(step.id,cut.results)
        self.assertNotEqual(cut.latest_solid.volume,open_graph.latest_solid.volume)

    def test_group_cut_allows_exact_cross_bend_rectangle_only_with_explicit_option(self):
        _,_,_,folded,bend=fixture()
        spec=tracked_spec(folded,bend)
        frame=strip_fold_frame(spec,OPTIONS)
        expanded,_=append(folded,UNFOLD_KIND,OPTIONS)
        model,sketch,args=authored_punch_sketch(expanded,frame)
        a=frame.pattern.straight_legs[0][2]-2.
        b=frame.pattern.straight_legs[1][1]+2.
        points={**sketch.parameters['points'],'b':[a,9.],'c':[b,9.],'d':[b,11.],'e':[a,11.]}
        moved=model.replacing(replace(sketch,parameters={**sketch.parameters,'points':points}))
        with self.assertRaisesRegex(ValueError,'clear of the bend'):
            append(moved,UNFOLD_HOLE_KIND,args)
        cut,step=append(moved,UNFOLD_HOLE_KIND,{**args,SKETCH_CROSS_RECTANGLES:True})
        out,refold=append(cut,REFOLD_KIND,{})
        blank=flat_pattern_input(out,refold.id).develop(.5)
        self.assertEqual(len(blank.rectangles),1)
        self.assertEqual(len(blank.holes),1)
        self.assertEqual(len(blank.slots),1)
        self.assertAlmostEqual(blank.rectangles[0][2],4.+spec.bends[0].allowance(2.,.5))
        self.assertAlmostEqual(out.latest_solid.solids()[-1].volume,blank.area*2.,places=6)

    def test_cross_bend_groups_fail_atomically_when_the_rectangle_does_not_follow_the_axes(self):
        _,_,_,folded,bend=fixture()
        frame=strip_fold_frame(tracked_spec(folded,bend),OPTIONS)
        expanded,_=append(folded,UNFOLD_KIND,OPTIONS)
        model,sketch,args=authored_punch_sketch(expanded,frame)
        a=frame.pattern.straight_legs[0][2]-2.
        b=frame.pattern.straight_legs[1][1]+2.
        points={**sketch.parameters['points'],'b':[a,8.],'c':[b,9.],
                'd':[b-1./(b-a),10.],'e':[a-1./(b-a),9.]}
        model=model.replacing(replace(sketch,parameters={**sketch.parameters,'points':points}))
        before=model.to_data()
        with self.assertRaisesRegex(ValueError,'align with the developed'):
            append(model,UNFOLD_HOLE_KIND,{**args,SKETCH_CROSS_RECTANGLES:True})
        self.assertEqual(model.to_data(),before)

    def test_manufacturing_exports_and_pinned_flat_drawing_share_all_bend_coordinates(self):
        _,_,_,graph,bend=fixture()
        frame=strip_fold_frame(tracked_spec(graph,bend),OPTIONS)
        opened,_=append(graph,UNFOLD_KIND,OPTIONS)
        opened,_=punch(opened,frame,dict(x=5.,y=8.,diameter=2.))
        closed,refold=append(opened,REFOLD_KIND,{})
        spec=flat_pattern_input(closed,refold.id)
        p=spec.develop(.43)
        saved=drawing=None
        with TemporaryDirectory() as tmp:
            directory=Path(tmp)
            dxf=export_flat_pattern_dxf(p,directory/'all.dxf',extents=True)
            data=ezdxf.readfile(dxf)
            self.assertEqual(data.units,4)
            m=data.modelspace()
            self.assertEqual(len(m.query('LINE[layer=="BEND_EXTENTS"]')),4)
            self.assertEqual(len(m.query('CIRCLE[layer=="CUT_INNER"]')),1)
            for guide in p.bend_guides:
                layer='BEND_CENTER_UP' if guide.direction=='positive' else 'BEND_CENTER_DOWN'
                line,=m.query(f'LINE[layer=="{layer}"]')
                np.testing.assert_allclose(tuple(line.dxf.start)[:2],guide.center[0])
            first,second=export_split_flat_pattern_dxf(p,directory/'combined.dxf',extents=True)
            self.assertEqual(len(ezdxf.readfile(first).modelspace().query('LINE')),0)
            self.assertEqual(len(ezdxf.readfile(second).modelspace().query('LINE')),6)
            path=export_bend_table_csv(spec,.43,directory/'bends.csv')
            with path.open(newline='') as stream:
                rows=list(csv.DictReader(stream))
            self.assertEqual(len(rows),2)
            for i,(row,guide,bend) in enumerate(zip(rows,p.bend_guides,spec.bends,strict=True)):
                self.assertEqual(row['direction'],'UP' if i==0 else 'DOWN')
                self.assertAlmostEqual(float(row['sweep_angle_deg']),bend.angle)
                self.assertAlmostEqual(float(row['bend_allowance_mm']),bend.allowance(spec.thickness,.43))
                self.assertAlmostEqual(float(row['center_a_x_mm']),guide.center[0][0])
            saved,item=append(closed,SHEET_FLAT_PATTERN_KIND,{'k':.43,'centerline':True,'extents':True})
            snapshot=directory/'multi.fcad'
            save_snapshot(snapshot,saved.latest_solid,[],[],feature_graph=saved)
            source=read_flat_drawing_source(snapshot)
            args=flat_drawing_arguments(source,item.id,'1:1')
            step=Feature.create('Shop drawing',FLAT_DRAWING_KIND,args)
            drawing=FeatureGraph([step]).results[step.id]
            self.assertEqual(len(drawing.guides),2)
            self.assertEqual(len(drawing.circles),1)
            self.assertEqual(drawing.guides[1][2],p.bend_guides[1].center)

    def test_archive_version_requires_expanded_sheet_even_in_undo_and_redo(self):
        original,_,_,graph,bend=fixture()
        with TemporaryDirectory() as tmp:
            for index,(active,state) in enumerate(((graph,None),(original,{'undo':[graph.to_data()],'redo':[]}),
                                                    (original,{'undo':[],'redo':[graph.to_data()]}))):
                path=Path(tmp)/f'multi{index}.fcad'
                save_snapshot(path,active.latest_solid,[],[],feature_graph=active,graph_history=state)
                self.assertEqual(archive_version(path),238)
                result=load_snapshot(path,include_feature_graph=True)[-1]
                self.assertEqual(result.to_data(),active.to_data())
                bad_version(path,237)
                with self.assertRaisesRegex(ValueError,'parallel sheet bend archive version'):
                    load_snapshot(path)

    def test_neutral_axis_uses_unequal_bend_allowances_without_changing_cad(self):
        _,_,_,graph,bend=fixture()
        solid=graph.latest_solid
        spec=tracked_spec(graph,bend)
        p=spec.develop(.61)
        expected=sum(radians(angle)*(radius+.61*spec.thickness) for radius,angle,_ in FORM)
        self.assertAlmostEqual(p.allowance,expected)
        self.assertNotEqual(p.allowances[0],p.allowances[1])
        self.assertAlmostEqual(p.length,sum(spec.legs)+expected)
        self.assertIs(graph.latest_solid,solid)


class ParallelBendPanelTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def viewport(self, graph):
        scene=pv.Plotter(off_screen=True,window_size=(850,610))
        self.addCleanup(scene.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(self.close_widget,owner.window)
        owner.operation_panel=QtWidgets.QFrame(owner.window)
        owner.operation_panel.hide()
        owner.operation_title=QtWidgets.QToolButton(owner.operation_panel)
        owner.operation_title.setCheckable(True)
        owner.operation_content=QtWidgets.QWidget(owner.operation_panel)
        QtWidgets.QVBoxLayout(owner.operation_content)
        owner.operation_scroll=QtWidgets.QScrollArea(owner.operation_panel)
        owner.sync_cube_navigation=Mock()
        owner.report_status=Mock()
        owner.panel_inputs=PanelInputs(owner)
        owner.action_manager=manager=ActionManager(scene)
        manager.install_parametric_graph(graph,reset_history=True)
        return scene,manager,owner

    def close_widget(self, widget):
        widget.close()
        widget.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(widget,QtCore.QEvent.DeferredDelete)

    def act(self, owner, launch, inspect):
        failures=[]
        fired=[]
        def execute():
            dialog=owner.panel_inputs.active_dialog
            try:
                self.assertIsNotNone(dialog)
                self.assertIs(dialog.parent(),owner.operation_content)
                self.assertFalse(owner.operation_panel.property('verticallyCentered'))
                fired.append(dialog.objectName())
                inspect(dialog)
            except Exception as exc:
                failures.append(exc)
                dialog.reject()
        QtCore.QTimer.singleShot(0,execute)
        result=launch()
        QtCore.QCoreApplication.sendPostedEvents(None,QtCore.QEvent.DeferredDelete)
        if failures:
            raise failures[0]
        self.assertTrue(fired)
        self.assertTrue(owner.operation_panel.isHidden())
        return result

    @staticmethod
    def button(dialog, text):
        return next(button for button in dialog.findChildren(QtWidgets.QPushButton) if button.text()==text)

    def test_native_add_order_preview_cancel_apply_and_single_undo(self):
        graph,base,_,_,_=fixture()
        scene,manager,owner=self.viewport(graph)
        original=scene.actors['main_part']
        def fill(dialog, accept=False):
            picker=dialog.picks
            picker.setCurrentIndex(1)  # Add in descending order; persisted order is geometric.
            dialog.add.click()
            dialog.add.click()
            self.assertEqual(len(dialog.rows),2)
            self.assertLess(dialog.rows[0].pick.station,dialog.rows[1].pick.station)
            dialog.rows[0].angle.setText('70')
            dialog.rows[1].direction.setCurrentIndex(1)
            dialog.stationary.setCurrentIndex(1)
            dialog.preview.click()
            self.assertIn('sheet-parallel-bend-preview',scene.actors)
            self.assertFalse(scene.actors['sheet-parallel-bend-preview'].GetPickable())
            self.assertFalse(original.GetVisibility())
            self.assertIs(manager.parametric_graph,graph)
            dialog.rows[0].radius.setText('2')
            self.assertNotIn('sheet-parallel-bend-preview',scene.actors)
            if accept:
                dialog.apply.click()
            else:
                dialog.reject()
        self.assertFalse(self.act(owner,lambda:open_parallel_bend(owner),fill))
        self.assertTrue(original.GetVisibility())
        self.assertFalse(manager.graph_undo)
        self.assertTrue(self.act(owner,lambda:open_parallel_bend(owner),lambda dialog:fill(dialog,True)))
        result=manager.parametric_graph
        self.assertEqual(result.features[-1].kind,PARALLEL_BEND_KIND)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())

    def test_preselected_stationary_face_and_bend_seed_under_cube_form(self):
        _,_,_,graph,bend=fixture()
        scene,manager,owner=self.viewport(graph)
        spec=tracked_spec(graph,bend)
        target=graph.latest_solid.solids()[-1]
        sheet_faces=target.faces()
        chosen=set()
        for index,face in enumerate(graph.latest_solid.faces()):
            if not any(face.is_same(peer) for peer in sheet_faces):
                continue
            try:
                if stationary_panel_for_face(spec,face)==2:
                    chosen.add(index)
            except ValueError:
                pass
            try:
                if bend_for_face(spec,face)==1:
                    chosen.add(index)
            except ValueError:
                pass
        self.assertEqual(len(chosen),4)
        manager.selected_face_ids=chosen
        def see(dialog):
            station=dialog.findChild(QtWidgets.QComboBox,'sheetUnfoldStationary')
            self.assertEqual(station.currentData(),2)
            checks=[dialog.findChild(QtWidgets.QCheckBox,f'selectParallelBend_{i}') for i in range(2)]
            self.assertEqual([box.isChecked() for box in checks],[False,True])
            self.button(dialog,'Preview').click()
            self.assertIn('sheet-development-preview',scene.actors)
            self.assertFalse(scene.actors['sheet-development-preview'].GetPickable())
            self.button(dialog,'OK').click()
        self.assertTrue(self.act(owner,lambda:open_sheet_unfold_operation(owner,UNFOLD_KIND),see))
        result=manager.parametric_graph
        step=result.features[-1]
        self.assertEqual(step.parameters['stationary'],2)
        self.assertEqual(step.parameters['selected_bends'],[1])
        self.assertNotIn('sheet-development-preview',scene.actors)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertIsNot(result,graph)

    def test_group_cut_ui_checked_profiles_persist_and_refold_as_one_step(self):
        _,_,_,graph,bend=fixture()
        frame=strip_fold_frame(tracked_spec(graph,bend),OPTIONS)
        expanded,_=append(graph,UNFOLD_KIND,OPTIONS)
        open_graph,sketch,_=authored_punch_sketch(expanded,frame)
        scene,manager,owner=self.viewport(open_graph)
        def select(dialog):
            method=dialog.findChild(QtWidgets.QComboBox,'sheetPunchMethod')
            method.setCurrentIndex(method.findData('sketch'))
            selector=dialog.findChild(QtWidgets.QComboBox,'sheetPunchSketch')
            selector.setCurrentIndex(selector.findData(sketch.id))
            regions=dialog.findChild(QtWidgets.QListWidget,'sheetPunchRegions')
            self.assertEqual(regions.count(),3)
            for i in (0,2):
                regions.item(i).setCheckState(QtCore.Qt.Checked)
            self.button(dialog,'Preview').click()
            self.assertIn('sheet-development-preview',scene.actors)
            self.button(dialog,'OK').click()
        self.assertTrue(self.act(owner,lambda:open_sheet_unfold_operation(owner,UNFOLD_HOLE_KIND),select))
        cut_graph=manager.parametric_graph
        step=cut_graph.features[-1]
        self.assertEqual(step.parameters[CUT_SKETCH],sketch.id)
        self.assertEqual(len(step.parameters[CUT_PROFILES]),2)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(self.act(owner,lambda:open_sheet_unfold_operation(owner,REFOLD_KIND),
                                 lambda dialog:self.button(dialog,'OK').click()))
        final=manager.parametric_graph
        pattern=flat_pattern_input(final,final.latest_solid_id).develop(.5)
        self.assertEqual(len(pattern.holes)+len(pattern.rectangles)+len(pattern.slots),2)
        self.assertEqual(len(manager.graph_undo),2)

    def test_across_bend_ui_stores_two_native_panel_anchors_and_no_rotation(self):
        _,_,_,graph,bend=fixture()
        frame=strip_fold_frame(tracked_spec(graph,bend),OPTIONS)
        expanded,_=append(graph,UNFOLD_KIND,OPTIONS)
        scene,manager,owner=self.viewport(expanded)
        left=frame.pattern.straight_legs[0][2]-2.
        right=frame.pattern.straight_legs[1][1]+2.
        def select(dialog):
            shape=dialog.findChild(QtWidgets.QComboBox,'sheetPunchShape')
            shape.setCurrentIndex(shape.findData('across'))
            values={'CenterX':(left+right)*.5,'CenterY':8.,'Width':right-left,'Height':3.}
            for label,value in values.items():
                dialog.findChild(QtWidgets.QDoubleSpinBox,'sheetPunch'+label).setValue(value)
            self.assertTrue(dialog.findChild(QtWidgets.QDoubleSpinBox,'sheetPunchRotation').isHidden())
            self.button(dialog,'Preview').click()
            self.assertIn('sheet-development-preview',scene.actors)
            self.button(dialog,'OK').click()
        self.assertTrue(self.act(owner,lambda:open_sheet_unfold_operation(owner,UNFOLD_HOLE_KIND),select))
        actual=manager.parametric_graph.features[-1].parameters[CROSS_BEND_CUT]
        self.assertEqual((actual['first_panel'],actual['last_panel']),(0,1))
        self.assertEqual(actual['height'],3.)
        self.assertEqual(len(manager.graph_undo),1)

    def test_review_flat_pattern_renders_total_allowance_and_does_not_change_model(self):
        _,_,_,graph,bend=fixture()
        _,manager,owner=self.viewport(graph)
        spec=flat_pattern_input(graph,bend.id)
        dialog=FlatPatternDialog(owner,spec,'mm',lambda text:text)
        self.addCleanup(self.close_widget,dialog)
        dialog.k.setValue(.65)
        dialog.view.resize(420,210)
        self.assertFalse(dialog.view.grab().isNull())
        self.assertIn('Total bend allowance',dialog.dimensions.text())
        self.assertEqual(dialog.pattern, spec.develop(.65))
        self.assertIs(manager.parametric_graph,graph)

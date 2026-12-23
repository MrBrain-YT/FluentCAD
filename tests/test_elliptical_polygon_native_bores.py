"""Native planar caps supply stable, reviewed polygon holes to the elliptic Loft."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad

from UI.main.loft_dialog import LoftDialog
from UI.model.closed_elliptical_polygon_loft import ELLIPTICAL_POLYGON_RING
from UI.model.feature_graph import FeatureGraph, feature_dependencies
from UI.model.loft_corner_mapping import corner_options
from UI.model.loft_rims import section_rims
from UI.model.loft_section_sources import (
    NATIVE_BORE_PREFIX, NATIVE_LOFT_BORE_ARCHIVE, loft_face_selection, loft_native_rims,
    native_loft_bores_used,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_elliptical_polygon_combined import CENTERS, MIXED, face_geometry, graph_recipe
from test_parallel_sweep_native import volume
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_zz_sweep_native_guides as viewport


def stock_at_sections(outlines=MIXED, offsets=CENTERS):
    chart, caps, anchors, _ = face_geometry(outlines, offsets)
    centers = [cad.Face(cap.outer_wire()).center(cad.CenterOf.MASS) for cap in caps]
    prisms = []
    for cap, center in zip(caps, centers, strict=True):
        ray = center - chart.plane.origin
        direction = chart.plane.z_dir.cross(ray).normalized()
        prisms.append(cad.Solid.extrude(cap, direction * .4))
    return chart, caps, anchors, centers, prisms


def select_face(shape, center, holes=2):
    index, = [index for index, face in enumerate(shape.faces())
              if face.geom_type == cad.GeomType.PLANE and len(face.inner_wires()) == holes
              and (cad.Face(face.outer_wire()).center(cad.CenterOf.MASS) - center).length < 1.e-7]
    return index


def native_recipe():
    sketch_graph, loft, datum = graph_recipe()
    chart, _, anchors, centers, prisms = stock_at_sections()
    stock = viewport.frozen('Referenced caps', cad.Compound(prisms[:3]))
    graph = FeatureGraph([*sketch_graph.features, stock])
    shape = graph.results[stock.id]
    names = graph.body_names[stock.id]
    self_faces = [select_face(shape, center) for center in centers[:3]]
    self_rims, sections, refs = [], [], []
    for i, index in enumerate(self_faces):
        face = shape.faces()[index]
        selection = loft_face_selection(shape, stock.id, names, index)
        sections.append(selection)
        rims = loft_native_rims(face, selection=selection, shape=shape, names=names, allow_named_bores=True)
        ray = (centers[i] - chart.plane.origin).normalized()
        self_rims.append(tuple(key for key, _ in sorted(rims[1:], key=lambda row: row[1].center().dot(ray))))
        choices = corner_options(stock.id,shape,face,names,outer_only=True)
        ref, = [ref for _, ref, position in choices if (position - anchors[i]).length < 1.e-7]
        refs.append(ref)
    last = loft.parameters['sections'][-1]
    result = graph.results[last['sketch_id']]
    ray = (centers[-1] - chart.plane.origin).normalized()
    rims = section_rims(result,result.profiles[last['profile_index']])
    self_rims.append(tuple(key for key, _ in sorted(rims[1:],key=lambda row:row[1].center().dot(ray))))
    sections.append(last)
    refs.append(loft.parameters['loft_corner_refs'][-1])
    links = [[i,j,k] for i,(left,right) in enumerate(zip(self_rims,(*self_rims[1:],self_rims[0]),strict=True))
             for j,k in zip(left,right,strict=True)]
    operation = replace(loft, parameters={**loft.parameters, 'sections':sections, 'loft_corner_refs':refs,'hole_matches':links})
    return graph, operation, stock, datum, self_faces


class NativeBoreIdentityTest(unittest.TestCase):
    def test_exact_local_identity_ignores_rigid_locations_and_uses_actual_owner(self):
        _, _, _, centers, prisms = stock_at_sections()
        body, = prisms[:1]
        index = select_face(body, centers[0])
        names = ('station',)
        selection = loft_face_selection(body,'stock',names,index)
        face = body.faces()[index]
        self.assertIs(selection['face_reference']['body_frame'],True)
        def keys(shape, face, names, enabled=True):
            return {key for key, _ in loft_native_rims(face,selection=selection,shape=shape,
                                                      names=names,allow_named_bores=enabled)[1:]}

        expected = keys(body,face,names)
        self.assertEqual(len(expected),2)
        self.assertTrue(all(key.startswith(NATIVE_BORE_PREFIX) for key in expected))
        pose = cad.Pos(11.,-22.,7.) * cad.Rot(23.,17.,-49.)
        moved = body.moved(pose)
        moved_center = cad.Vertex(*centers[0]).moved(pose).center()
        moved_face = moved.faces()[select_face(moved,moved_center)]
        self.assertEqual(keys(moved,moved_face,names),expected)
        self.assertEqual(keys(body,face,names,False),{None})
        self.assertEqual(keys(body,face,(None,)),{None})
        self.assertEqual(keys(body,face,('different-name',)),{None})
        self.assertEqual(keys(body,moved_face,names),{None})

    def test_displaced_hole_changes_only_its_full_key_unlike_native_order(self):
        _, _, _, centers, rows = stock_at_sections()
        offset = ((CENTERS[0][0][0]-.06,CENTERS[0][0][1]),*CENTERS[0][1:])
        _, _, _, _, changed = stock_at_sections(offsets=(offset,CENTERS[1]))
        names = ('stock',)
        def key_set(shape):
            index = select_face(shape,centers[0])
            return {key for key,_ in loft_native_rims(
                shape.faces()[index],selection=loft_face_selection(shape,'stock',names,index),
                shape=shape,names=names,allow_named_bores=True)[1:]}
        before, after = key_set(rows[0]), key_set(changed[0])
        self.assertEqual(len(before-after),1)
        self.assertEqual(len(after-before),1)
        self.assertEqual(len(before&after),1)


class NativeBoreWorkflowTest(unittest.TestCase):
    def test_mixed_model_faces_and_sketch_preserve_shape_and_replay_saved_rim_keys(self):
        graph, operation, stock, _, _ = native_recipe()
        self.assertTrue(native_loft_bores_used(operation.parameters))
        self.assertIn(stock.id,feature_dependencies(operation))
        built = graph.inserting(len(graph.features),[operation])
        source_graph, source_operation, _ = graph_recipe()
        baseline = source_graph.inserting(len(source_graph.features),[source_operation])
        native = built.latest_solid.solids()[-1]
        self.assertEqual(len(native.shells()),3)
        self.assertAlmostEqual(volume(native),volume(baseline.latest_solid),delta=4.e-5)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'native-elliptical-rims.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            loaded = load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(operation.id),operation)
            self.assertAlmostEqual(volume(loaded.latest_solid.solids()[-1]),volume(native),delta=1.e-7)
            with ZipFile(file) as old:
                entries = {name:old.read(name) for name in old.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'],NATIVE_LOFT_BORE_ARCHIVE)
            meta['version'] -= 1
            entries['manifest.json'] = json.dumps(meta)
            with ZipFile(file,'w') as archive:
                for name,data in entries.items():
                    archive.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'native Loft bore archive'):
                load_snapshot(file)

    def test_saved_rim_does_not_transfer_to_another_contour_after_stock_edit(self):
        graph, operation, stock, _, _ = native_recipe()
        built = graph.inserting(len(graph.features),[operation])
        offset = ((CENTERS[0][0][0]-.06,CENTERS[0][0][1]),*CENTERS[0][1:])
        _, _, _, _, changed = stock_at_sections(offsets=(offset,CENTERS[1]))
        new = viewport.frozen(stock.name,cad.Compound(changed[:3]))
        with self.assertRaisesRegex(ValueError,'missing or ambiguous'):
            built.replacing(replace(stock, parameters=new.parameters))
        self.assertEqual(built.feature_step(operation.id),operation)
        bad = [row[:] for row in operation.parameters['hole_matches']]
        bad[0][1] = NATIVE_BORE_PREFIX + 'not-a-key'
        with self.assertRaisesRegex(ValueError,'Invalid native Loft bore identity'):
            graph.inserting(len(graph.features),[replace(operation,parameters={**operation.parameters,'hole_matches':bad})])


class NativeBoreViewportTest(unittest.TestCase):
    setUpClass = classmethod(viewport.NativeGuideViewportTest.setUpClass.__func__)
    fixture = viewport.NativeGuideViewportTest.fixture

    def test_timeline_editor_presents_body_and_sketch_rims_and_restores_mode_after_switch(self):
        graph, operation, _, _, _ = native_recipe()
        built = graph.inserting(len(graph.features),[operation])
        manager = self.fixture(built)
        edit = LoftDialog(manager,feature_id=operation.id)
        self.addCleanup(dispose_viewport_test_widget,edit)
        self.assertEqual(edit.ring_sections.currentData(),'elliptical_resample_bores')
        self.assertTrue(edit.ok.isEnabled(),edit.message.text())
        edit.match_holes.setChecked(True)
        edit.match_interval.setCurrentIndex(2)
        self.assertEqual(edit.match_list.count(),2)
        self.assertTrue(any(key.startswith(NATIVE_BORE_PREFIX) for _,key in edit.hole_actors.values()))
        self.assertTrue(any(not key.startswith(NATIVE_BORE_PREFIX) for _,key in edit.hole_actors.values()))
        edit.ring_sections.setCurrentIndex(edit.ring_sections.findData('elliptical_resample'))
        self.assertFalse(edit.ok.isEnabled())
        edit.ring_sections.setCurrentIndex(edit.ring_sections.findData('elliptical_resample_bores'))
        self.assertTrue(edit.ok.isEnabled(),edit.message.text())
        updated = edit.candidate.feature_step(operation.id)
        self.assertEqual(updated.parameters['hole_matches'],operation.parameters['hole_matches'])
        self.assertEqual(updated.parameters[ELLIPTICAL_POLYGON_RING],operation.parameters[ELLIPTICAL_POLYGON_RING])
        edit.reject()
        self.assertIs(manager.parametric_graph,built)

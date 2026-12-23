"""Open Loft manually pairs round holes on actual native planar end faces."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad

from UI.main.loft_dialog import LoftDialog
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.loft_section_sources import (
    NATIVE_CONIC_BORE_PREFIX, NATIVE_OPEN_LOFT_BORE_ARCHIVE,
    loft_face_selection, loft_native_rims, native_loft_bores_used,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_elliptical_polygon_native_bores import select_face
from test_parallel_sweep_native import volume
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_zz_sweep_native_guides as viewport


def cap(z, points, *, angle=21., major=.55):
    exterior = cad.Wire.make_rect(14., 14., cad.Plane(origin=(0.,0.,z)))
    axis = cad.Vector(math.cos(math.radians(angle)),math.sin(math.radians(angle)),0.)
    ellipse_plane = cad.Plane((*points[1],z), x_dir=axis, z_dir=(0.,0.,1.))
    holes = [cad.Wire.make_circle(.42,cad.Plane(origin=(*points[0],z))),
             cad.Wire.make_ellipse(major,.34,plane=ellipse_plane)]
    return cad.Face(exterior,holes if z < 5. else holes[::-1])


def target_caps(major=.55):
    first = cap(0.,((-3.,0.),(3.,0.)))
    last = cap(10.,((0.,3.),(0.,-3.)),major=major)
    return (cad.Solid.extrude(first,(0,0,-.8)),cad.Solid.extrude(last,(0,0,.8)))


def reviewed(shape, ident, names, index):
    shot = loft_face_selection(shape, ident, names, index)
    rims = loft_native_rims(shape.faces()[index],selection=shot,shape=shape,names=names,
                            allow_named_bores=True,allow_conics=True)
    by_type = {wire.outer_wire().edges()[0].geom_type.name:key for key,wire in rims[1:]}
    return shot, by_type


def fixture(major=.55):
    stock = viewport.frozen('Two drilled caps',cad.Compound(target_caps(major)))
    graph = FeatureGraph([stock])
    shape = graph.results[stock.id]
    names = graph.body_names[stock.id]
    nodes = [select_face(shape,cad.Vector(0,0,z)) for z in (0.,10.)]
    pairs = [reviewed(shape,stock.id,names,index) for index in nodes]
    labels = ('CIRCLE','ELLIPSE')
    matches = [[0,pairs[0][1][curve],pairs[1][1][curve]] for curve in labels]
    operation = Feature.create('Open conic holes', 'loft', {
        'sections': [row[0] for row in pairs], 'hole_matches': matches})
    return graph,operation,stock,nodes


class OpenNativeBoreGeometryTest(unittest.TestCase):
    def test_native_conic_key_is_independent_of_location_and_closed_edge_seam(self):
        shape, _ = target_caps()
        location = cad.Pos(13.,-11.,26.) * cad.Rot(37.,22.,-18.)
        names = ('cap',)
        original = reviewed(shape,'stock',names,select_face(shape,cad.Vector(0.,0.,0.)))[1]
        placed = shape.moved(location)
        center = cad.Vertex(0.,0.,0.).moved(location).center()
        rotated = reviewed(placed,'stock',names,select_face(placed,center))[1]
        self.assertEqual(original,rotated)
        shifted_ellipse = cad.Solid.extrude(cap(0.,((-3.,0.),(3.,0.)),angle=201.),(0,0,-.8))
        shifted = reviewed(shifted_ellipse,'stock',names,select_face(shifted_ellipse,cad.Vector(0.,0.,0.)))[1]
        self.assertEqual(original,shifted)
        moved_ellipse_axis = cad.Solid.extrude(cap(0.,((-3.,0.),(3.,0.)),angle=39.),(0,0,-.8))
        after = reviewed(moved_ellipse_axis,'stock',names,select_face(moved_ellipse_axis,cad.Vector(0.,0.,0.)))[1]
        self.assertEqual(original['CIRCLE'],after['CIRCLE'])
        self.assertNotEqual(original['ELLIPSE'],after['ELLIPSE'])
        self.assertTrue(all(key.startswith(NATIVE_CONIC_BORE_PREFIX) for key in original.values()))

    def test_different_support_arcs_are_not_one_complete_conic(self):
        points = [cad.Vector(x,y,0) for x,y in ((-3.42,0.),(-3.,.42),(-2.58,0.),(-3.,-.58))]
        first = cad.Edge.make_three_point_arc(points[0],points[1],points[2])
        second = cad.Edge.make_three_point_arc(points[2],points[3],points[0])
        rim = cad.Wire((first,second))
        exterior = cad.Wire.make_rect(14.,14.)
        body = cad.Solid.extrude(cad.Face(exterior,[rim]),(0,0,-1.))
        index = select_face(body,cad.Vector(0.,0.,0.),holes=1)
        selection = loft_face_selection(body,'blank',('native',),index)
        _, inner = loft_native_rims(body.faces()[index],selection=selection,shape=body,names=('native',),
                                    allow_named_bores=True,allow_conics=True)
        self.assertIsNone(inner[0])

class OpenNativeBoreHistoryTest(unittest.TestCase):
    def test_explicit_circular_and_elliptical_paths_cut_expected_intermediate_sections(self):
        graph, operation, stock, _ = fixture()
        self.assertTrue(native_loft_bores_used(operation.parameters))
        self.assertEqual(feature_dependencies(operation),{stock.id})
        built = graph.inserting(len(graph.features),[operation])
        solid = built.latest_solid.solids()[-1]
        self.assertTrue(solid.is_valid)
        self.assertTrue(solid.is_inside(cad.Vector(0.,0.,5.)))
        self.assertFalse(solid.is_inside(cad.Vector(-1.5,1.5,5.)))
        self.assertFalse(solid.is_inside(cad.Vector(1.5,-1.5,5.)))
        self.assertTrue(solid.is_inside(cad.Vector(-1.5,-1.5,5.)))
        # Every section of the two slanted voids has the original constant
        # area. Their horizontal centroids translate, not rotate.
        wanted = 10. * (14.**2 - math.pi * (.42**2 + .55*.34))
        self.assertAlmostEqual(volume(solid),wanted,delta=2.e-5)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'open-native-holes.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            loaded = load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(operation.id),operation)
            self.assertAlmostEqual(volume(loaded.latest_solid.solids()[-1]),wanted,delta=2.e-5)
            with ZipFile(file) as old:
                entries = {name:old.read(name) for name in old.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'],NATIVE_OPEN_LOFT_BORE_ARCHIVE)
            manifest['version'] -= 1
            entries['manifest.json'] = json.dumps(manifest)
            with ZipFile(file,'w') as archive:
                for name,data in entries.items():
                    archive.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'native Open Loft bore archive'):
                load_snapshot(file)

    def test_radius_edit_does_not_transfer_an_explicit_native_hole_match(self):
        graph, operation, stock, _ = fixture()
        built = graph.inserting(len(graph.features),[operation])
        revised, revised_operation, replacement, _ = fixture(major=.62)
        changed = replace(stock,parameters=replacement.parameters)
        with self.assertRaisesRegex(ValueError,'missing or ambiguous'):
            built.replacing(changed)
        # Re-pinning the edited planar faces still cannot transfer the old
        # reviewed bore key to the reshaped ellipse on the same cap.
        reselected = replace(operation,parameters={**operation.parameters,
                             'sections':revised_operation.parameters['sections']})
        with self.assertRaisesRegex(ValueError,'manually matched hole.*missing or ambiguous'):
            revised.inserting(len(revised.features),[reselected])
        no_face = {**operation.parameters, 'sections': [{'sketch_id':'not-a-cap'}]*2}
        with self.assertRaisesRegex(ValueError,'requires a named planar source face'):
            native_loft_bores_used(no_face)


class OpenNativeBoreViewportTest(unittest.TestCase):
    setUpClass = classmethod(viewport.NativeGuideViewportTest.setUpClass.__func__)
    fixture = viewport.NativeGuideViewportTest.fixture

    def test_author_actual_conic_pairs_in_the_view_then_reopen_and_undo(self):
        graph, feature, stock, indices = fixture()
        manager = self.fixture(graph)
        # Match the scene's native planar selections before opening Loft.
        manager.current_part = graph.latest_solid
        manager.selected_face_ids = list(indices)
        manager.selected_face_id = indices[0]
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=([],[])):
            dialog = LoftDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        self.assertEqual(dialog.sections,[(stock.id,index) for index in indices])
        self.assertTrue(dialog.match_holes.isEnabled())
        dialog.match_holes.setChecked(True)
        for level,left,right in feature.parameters['hole_matches']:
            dialog.match_interval.setCurrentIndex(level)
            for side,key in enumerate((left,right)):
                actor = next(actor for actor,info in dialog.hole_actors.items() if info==(side,key))
                picker = SimpleNamespace(GetActor=lambda:actor)
                with patch.object(manager,'_pick_actor',return_value=picker):
                    dialog._pick_hole()
        self.assertEqual(dialog.match_list.count(),2)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        candidate = dialog.candidate
        authored = candidate.features[-1]
        self.assertEqual(authored.parameters['hole_matches'],feature.parameters['hole_matches'])
        self.assertIs(manager.parametric_graph,graph)
        dialog.reject()
        manager.install_parametric_graph(candidate,record=True)
        edit = LoftDialog(manager,feature_id=authored.id)
        self.addCleanup(dispose_viewport_test_widget,edit)
        self.assertTrue(edit.ok.isEnabled(),edit.message.text())
        self.assertEqual(edit.candidate.feature_step(authored.id).parameters['hole_matches'],
                         authored.parameters['hole_matches'])
        edit.reject()
        self.assertTrue(manager.undo_solid())

"""A native pair may have its only affine crossing direction in the second parameter."""
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from PySide6 import QtWidgets

from UI.model.exact_spline_spline_section import (
    EXACT_SPLINE_SPLINE_SECTION, EXACT_SPLINE_SPLINE_V_ARCHIVE, EXACT_SPLINE_SPLINE_V_SECTION,
    SplineSectionAxisError, exact_spline_spline_sections,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection, same_surface_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_spline_spline_openings import intervals
from test_exact_spline_spline_recovered import pair, point
from test_planar_patch_surface import _brep
from test_spline_projection_openings import with_openings
import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport


def transposed_pair(reverse_second=False):
    faces=[]
    for i, original in enumerate(pair('split')):
        surface = BRep_Tool.Surface_s(original.wrapped).Copy()
        surface.ExchangeUV()
        if reverse_second and i == 1:
            surface.VReverse()
        faces.append(cad.Face(BRepBuilderAPI_MakeFace(surface,0.,1.,0.,1.,1.e-7).Face()))
    return tuple(faces)


def fixture():
    bodies = tuple(Feature.create(f'Native spline stock {i+1}','frozen_body', {
        'brep':encode_body(cad.Part([cad.Solid.extrude(cap,(0.,0.,-3.))])),
    }) for i,cap in enumerate(transposed_pair(True)))
    datum = Feature.create('Section plane','datum_plane',{})
    sketch = Feature.create('Exact V crossing','planar_sketch',{'entities':[]},datum.id)
    graph = FeatureGraph([*bodies,datum,sketch])
    shapes = [graph.results[body.id] for body in bodies]
    indices = [max((i for i,f in enumerate(shape.faces()) if f.geom_type==cad.GeomType.BEZIER),
                   key=lambda i: shape.faces()[i].center().Z) for shape in shapes]
    return graph,bodies,shapes,indices,sketch


def make_link(graph,bodies,shapes,indices,**kwargs):
    a,b=bodies
    return make_face_pair_intersection(a.id,shapes[0],graph.body_names[a.id],indices[0],
                                       b.id,shapes[1],graph.body_names[b.id],indices[1],
                                       exact_spline_spline=True,**kwargs)


class TransverseVGeometryTest(unittest.TestCase):
    def assert_intervals(self, parts, expected):
        self.assertEqual(len(parts),len(expected))
        for actual,bounds in zip(intervals(parts),expected,strict=True):
            for x,y in zip(actual,bounds,strict=True):
                self.assertAlmostEqual(x,y,places=7)

    def test_only_second_parameter_is_affine_and_the_curve_is_native_under_rigid_pose(self):
        for reversed_second in (False,True):
            a,b = transposed_pair(reversed_second)
            original = _brep(a),_brep(b)
            with self.assertRaisesRegex(SplineSectionAxisError,'not affine-different'):
                exact_spline_spline_sections(a,b)
            result = exact_spline_spline_sections(a,b,transverse_axis='v')
            trim = (1.-math.sqrt(.6))*.5
            self.assert_intervals(result,((0.,trim),(1.-trim,1.)))
            pose = cad.Pos(16.,-21.,5.) * cad.Rot(23.,-29.,47.)
            rotated = exact_spline_spline_sections(a.moved(pose),b.moved(pose),transverse_axis='v')
            self.assertEqual(len(rotated),2)
            self.assertTrue(all(edge.geom_type in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE) for edge in rotated))
            for v in (.04,.09,.91,.98):
                witness = cad.Vertex(*point(v,'split')).moved(pose)
                self.assertLess(min(edge.distance_to(witness) for edge in rotated),2.e-7)
            self.assertEqual((_brep(a),_brep(b)),original)

    def test_openings_on_both_transposed_and_reversed_local_charts_clip_distinct_spans(self):
        first, second = transposed_pair(True)
        a = with_openings(first,((.028,.052,.02,.12),))
        b = with_openings(second,((.944,.969,.87,.995),))
        parts = exact_spline_spline_sections(a,b,transverse_axis='v')
        trim = (1.-math.sqrt(.6))*.5
        self.assert_intervals(parts,((0.,.028),(.052,trim),(1.-trim,.944),(.969,1.)))
        self.assertGreater(min(edge.distance_to(cad.Vertex(*point(.040,'split'))) for edge in parts),.02)
        self.assertGreater(min(edge.distance_to(cad.Vertex(*point(.956,'split'))) for edge in parts),.02)


class TransverseVHistoryTest(unittest.TestCase):
    def test_auto_selection_preserves_a_distinct_saved_axis_and_archive(self):
        graph,bodies,shapes,indices,sketch = fixture()
        link, direct = make_link(graph,bodies,shapes,indices)
        self.assertEqual(link['direction_mode'],EXACT_SPLINE_SPLINE_V_SECTION)
        self.assertEqual(len(direct.edges),2)
        with self.assertRaisesRegex(SplineSectionAxisError,'not affine-different'):
            make_link(graph,bodies,shapes,indices,preserve_spline_spline=EXACT_SPLINE_SPLINE_SECTION)
        author, _ = make_link(graph,bodies,shapes,indices,
                              preserve_spline_spline=EXACT_SPLINE_SPLINE_V_SECTION)
        self.assertTrue(same_surface_projection(link,author))
        alternate = deepcopy(author)
        alternate['direction_mode'] = EXACT_SPLINE_SPLINE_SECTION
        alternate['source_face'], alternate['target_face'] = alternate['target_face'], alternate['source_face']
        self.assertTrue(same_surface_projection(link,alternate))
        graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
        feature = graph.feature_step(sketch.id)
        self.assertSetEqual(feature_dependencies(feature),{*(body.id for body in bodies),sketch.input_id})
        names = tuple(name for name,edge in direct.edges)
        with TemporaryDirectory() as loc:
            file = Path(loc,'transverse-v.fcad')
            save_snapshot(file,graph.latest_solid,[],[],feature_graph=graph)
            loaded = load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(sketch.id),feature)
            self.assertEqual(tuple(name for name,edge in loaded.results[sketch.id].linked_edges),names)
            with ZipFile(file) as original:
                files={name:original.read(name) for name in original.namelist()}
            meta=json.loads(files['manifest.json'])
            self.assertEqual(meta['version'],EXACT_SPLINE_SPLINE_V_ARCHIVE)
            meta['version']=538
            files['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as destination:
                for name,data in files.items():
                    destination.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'transverse V exact spline-pair archive'):
                load_snapshot(file)


class TransverseVViewportTest(unittest.TestCase):
    def test_exact_checkbox_previews_two_native_branches_without_switching_to_free_intersection(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,bodies,parts,indices,sketch = fixture()
        manager,_ = viewport.SketchSceneConstraintsTest.viewport(self,sketch,graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self,manager)
        self.addCleanup(viewport.dispose_viewport_test_widget,owner.window)

        def show(panel):
            panel.session=manager.sketch_modifier
            owner.sketch_modifier_panel=panel
            self.addCleanup(viewport.dispose_viewport_test_widget,panel)

        def choose(kind,title,*,allowed):
            wanted=bodies[1].id if title=='Choose the Second Solid' else bodies[0].id
            self.assertIn(wanted,allowed)
            return wanted

        owner.show_sketch_modifier_panel=show
        owner.choose_sketch_link_source=choose
        errors=[]
        owner.report_status=errors.append
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True),errors)
        panel,session=owner.sketch_modifier_panel,manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        checkbox=panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactSplineSpline')
        checkbox.setChecked(True)
        session._picked_source=lambda:indices[0]
        session._picked_target=lambda:indices[1]
        manager._on_click()
        manager._on_click()
        self.assertEqual(len(session.review_rows),2)
        self.assertEqual(session.preview_link['direction_mode'],EXACT_SPLINE_SPLINE_V_SECTION)
        session.original_mode=EXACT_SPLINE_SPLINE_V_SECTION
        relink,geometry=session._build_link(indices[1],graph,EXACT_SPLINE_SPLINE_V_SECTION,None)
        self.assertEqual(relink['direction_mode'],EXACT_SPLINE_SPLINE_V_SECTION)
        self.assertEqual(len(geometry.edges),2)
        self.assertEqual(manager.history_edit_graph.to_data(),graph.to_data())
        panel.apply_button.click()
        result=manager.history_edit_graph
        self.assertEqual(len(result.results[sketch.id].linked_edges),2)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),graph.to_data())

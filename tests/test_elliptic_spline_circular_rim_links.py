"""Archive and associated topology for a circular rim on an ellipse."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from zipfile import ZipFile

from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.ActionManager import ActionManager
from UI.model.project_to_surface import validate_surface_projection
from UI.model.sketch_spline_elliptic_circular_rim import (
    PLANAR_SPLINE_ELLIPTIC_RIM_ARCHIVE, PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST,
)
from UI.model.sketch_spline_elliptic_closest import ELLIPTIC_SPLINE_WITNESS, PLANAR_SPLINE_ELLIPTIC_CLOSEST
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_elliptic_spline_projection_links import rewrite_manifest, scene
from test_sketch_independent_surface_projection import dest_sketch, projection


def rim_scene():
    return scene(y=1.15, bore_x=-4., bore_radius=1.8)


class EllipticSplineCircularRimLinksTest(TestCase):
    def test_creation_selects_owned_rim_and_stays_native_after_parameter_edit(self):
        graph, drawing, source, face = rim_scene()
        link, geometry = projection(graph, source, face, closest=True)
        self.assertEqual(link['direction_mode'], PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST)
        self.assertEqual(link['section_roles'], ['projected', 'opening:1', 'projected', 'projected'])
        self.assertEqual(link[ELLIPTIC_SPLINE_WITNESS],
                         {'degrees': [2, 2], 'openings': ['circle', 'ellipse'], 'span': 1, 'opening': 1})
        expected_keys = [name for name, _ in geometry.edges]
        graph, sketch = dest_sketch(graph, drawing, link)
        graph.set_parameters({'bore': 2.})
        self.assertFalse(graph.link_issues)
        rebuilt = graph.results[sketch.id].linked_edges
        self.assertEqual([name for name, _ in rebuilt], expected_keys)
        self.assertAlmostEqual(BRepAdaptor_Curve(rebuilt[1][1].wrapped).Circle().Radius(), 2., places=8)
        graph.set_parameters({'bore': .5})
        self.assertIn(link['id'], graph.link_issues[sketch.id])
        cached = graph.results[sketch.id].linked_edges
        self.assertEqual([name for name, _ in cached], expected_keys)
        self.assertAlmostEqual(BRepAdaptor_Curve(cached[1][1].wrapped).Circle().Radius(), 2., places=8)
        new, _ = projection(graph, source, face, closest=True)
        self.assertEqual(new['direction_mode'], PLANAR_SPLINE_ELLIPTIC_CLOSEST)
        with self.assertRaisesRegex(ValueError, 'must cross'):
            projection(graph, source, face, closest=True, preserve_spline_elliptic_rim=True)
        graph.set_parameters({'bore': 1.7})
        self.assertFalse(graph.link_issues)

    def test_archive_pins_circle_owner_and_refuses_older_clear_material_schema(self):
        graph, drawing, source, face = rim_scene()
        link, geometry = projection(graph, source, face, closest=True)
        graph, receiver = dest_sketch(graph, drawing, link)
        with TemporaryDirectory() as folder:
            filename, old = (Path(folder, name) for name in ('rim.fcad', 'old.fcad'))
            save_snapshot(filename, None, [], [], feature_graph=graph)
            with ZipFile(filename) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], PLANAR_SPLINE_ELLIPTIC_RIM_ARCHIVE)
            rewrite_manifest(filename, old, lambda manifest: manifest.update(version=PLANAR_SPLINE_ELLIPTIC_RIM_ARCHIVE - 1))
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old, include_feature_graph=True)
            loaded = load_snapshot(filename, include_feature_graph=True)[-1]
        self.assertFalse(loaded.link_issues)
        record, = loaded.feature_step(receiver.id).parameters['links']
        self.assertEqual(record[ELLIPTIC_SPLINE_WITNESS], link[ELLIPTIC_SPLINE_WITNESS])
        self.assertEqual(record['section_roles'], link['section_roles'])
        self.assertEqual([name for name, _ in loaded.results[receiver.id].linked_edges],
                         [name for name, _ in geometry.edges])

    def test_invalid_span_and_circle_owner_cannot_validate(self):
        graph, _, source, face = rim_scene()
        original, _ = projection(graph, source, face, closest=True)
        for key, value in (('span', 2), ('span', True), ('opening', 2), ('opening', 0), ('degrees', [2])):
            modified = deepcopy(original)
            modified[ELLIPTIC_SPLINE_WITNESS][key] = value
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, 'rim witness'):
                validate_surface_projection(modified)
        modified = deepcopy(original)
        modified['section_roles'][1] = 'opening:2'
        with self.assertRaisesRegex(ValueError, 'rim witness'):
            validate_surface_projection(modified)

    def test_rim_review_has_visible_native_arc_and_original_mode_on_relink(self):
        graph, drawing, source, face = rim_scene()
        link, _ = projection(graph, source, face, closest=True)
        graph, receiver = dest_sketch(graph, drawing, link)
        manager = ActionManager(None)
        manager.sketch_editing = True
        manager.history_edit_graph, manager.history_edit_id = graph, receiver.id
        manager.plotter = Mock()
        manager.draw_sketch_edge = Mock(side_effect=lambda *a, **kw: Mock())
        manager.refresh_camera_clipping = Mock()
        session = SketchSurfaceProjectionSession(manager, source.id, face.id, lambda: ('closest', None),
                                                 repair_id=link['id'])
        try:
            session.source = next(iter(session.lines))
            session.face = 0
            session._preview_faces((0,))
            self.assertEqual(session.preview_link['direction_mode'], PLANAR_SPLINE_ELLIPTIC_RIM_CLOSEST)
            row, = session.review_rows
            self.assertEqual(row.pieces, 4)
            self.assertEqual([(piece.native_type, piece.role) for piece in row.details],
                             [('BEZIER', 'projected'), ('CIRCLE', 'opening:1'),
                              ('BEZIER', 'projected'), ('BEZIER', 'projected')])
        finally:
            session.close()

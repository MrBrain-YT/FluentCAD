"""Local-only Fusion downloads become standalone FluentCAD documents."""
import builtins
from concurrent.futures import ThreadPoolExecutor
import io
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import ezdxf
from OCP.IGESControl import IGESControl_Writer

from UI.model.fusion_geometry import SUPPORTED, convert
from UI.model.snapshot import load_snapshot, save_snapshot


_OBJ = b'mtllib ../outside.mtl\ncall ../outside.obj\nv 1 2 3\nv 3 2 3\nv 1 4 3\nf 1 2 3\n'
_STL = b"""solid triangle
 facet normal 0 0 1
  outer loop
   vertex 1 2 3
   vertex 3 2 3
   vertex 1 4 3
  endloop
 endfacet
endsolid triangle
"""


def _write_3mf(path, mode='Internal'):
    with ZipFile(path, 'w') as package:
        package.writestr('[Content_Types].xml', """
            <Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
              <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
              <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
            </Types>""")
        package.writestr('_rels/.rels', f"""
            <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
              <Relationship Target="/3D/part.model" TargetMode="{mode}" Id="root"
                Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
            </Relationships>""")
        package.writestr('3D/part.model', """
            <model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" unit="centimeter">
              <resources><object id="1"><mesh><vertices>
                <vertex x="1" y="2" z="3"/><vertex x="3" y="2" z="3"/><vertex x="1" y="4" z="3"/>
              </vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object></resources>
              <build><item objectid="1" transform="1 0 0 0 1 0 0 0 1 4 0 0"/></build>
            </model>""")


class FusionGeometryTest(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.output = self.root / 'Проекты'
        self.output.mkdir()
        self.target = self.output / 'Новая модель.fcad'

    def test_step_worker_preserves_multiple_solids_without_xcaf(self):
        raw = self.root / 'fixture.step'
        stock = cad.Compound([cad.Box(1, 2, 3), cad.Box(2, 3, 4).moved(cad.Location((10, 0, 0)))])
        self.assertTrue(cad.export_step(stock, raw))
        data = raw.read_bytes()
        with ThreadPoolExecutor(max_workers=1) as worker, patch.object(
                cad, 'import_step', side_effect=AssertionError('Do not follow assembly files')):
            for suffix in ('.step', '.STP'):
                source = self.root / ('Деталь' + suffix)
                source.write_bytes(data)
                target = self.output / (suffix[1:] + '.fcad')
                self.assertIsNone(worker.submit(convert, source, target).result())
                self.assertEqual(source.read_bytes(), data)
                source.unlink()
                current, _, _, graph = load_snapshot(target, include_feature_graph=True)
                self.assertEqual([f.kind for f in graph.features], ['frozen_body'])
                for part in (current, graph.latest_solid):
                    self.assertEqual(sorted(round(body.volume, 6) for body in part.solids()), [6., 24.])
                    self.assertAlmostEqual(part.bounding_box().max.X, 11.)

    def test_iges_sews_closed_faces_and_rejects_open_surfaces(self):
        raw = self.root / 'fixture.iges'
        stock = cad.Box(2, 3, 4)
        for shape, name in [(stock.faces()[0], 'Грань.iges'), (stock, 'Блок.IGS')]:
            writer = IGESControl_Writer('MM', 0)
            self.assertTrue(writer.AddShape(shape.wrapped))
            self.assertTrue(writer.Write(str(raw)))
            source = raw.rename(self.root / name)
            if shape is not stock:
                with self.assertRaises(ValueError):
                    convert(source, self.target)
                self.assertFalse(self.target.exists())
                continue
            convert(source, self.target)
            graph = load_snapshot(self.target, include_feature_graph=True)[-1]
            self.assertEqual(graph.features[0].kind, 'frozen_body')
            self.assertAlmostEqual(graph.latest_solid.volume, 24.)

    def test_meshes_keep_world_coordinates_and_embedded_3mf_units(self):
        for suffix, payload, minimum in [('.OBJ', _OBJ, [1, 2, 3]), ('.stl', _STL, [1, 2, 3]),
                                         ('.3mf', None, [50, 20, 30])]:
            source = self.root / ('Вход' + suffix)
            if payload:
                source.write_bytes(payload)
            else:
                _write_3mf(source)
            target = self.output / (suffix[1:] + '.fcad')
            convert(source, target)
            current, _, _, units, meshes = load_snapshot(target, include_units=True, include_meshes=True)
            self.assertIsNone(current)
            self.assertEqual(units, 'mm')
            mesh, = meshes
            self.assertNotIn(source.stem, mesh.name)
            self.assertEqual(mesh.geometry.triangle_count, 1)
            self.assertEqual(mesh.geometry.points.min(axis=0).tolist(), minimum)

    def test_obj_material_and_include_paths_are_never_opened(self):
        source = self.root / 'part.obj'
        source.write_bytes(_OBJ)

        def checked(opener):
            def guarded(file, *args, **kwargs):
                if not isinstance(file, int):
                    self.assertNotIn(Path(os.fsdecode(file)).name, ('outside.mtl', 'outside.obj'))
                return opener(file, *args, **kwargs)
            return guarded

        with (patch.object(builtins, 'open', checked(builtins.open)),
              patch.object(io, 'open', checked(io.open)),
              patch.object(os, 'open', checked(os.open))):
            convert(source, self.target)
        self.assertTrue(self.target.is_file())

    def test_dxf_is_editable_on_xy_and_uses_header_units(self):
        source = self.root / 'Контур.DXF'
        drawing = ezdxf.new(units=ezdxf.units.IN)
        drawing.modelspace().add_circle((1, 2), 3)
        drawing.saveas(source)
        convert(source, self.target)
        graph = load_snapshot(self.target, include_feature_graph=True)[-1]
        plane, sketch = graph.features
        self.assertEqual((plane.kind, sketch.kind), ('datum_plane', 'planar_sketch'))
        self.assertEqual(sketch.input_id, plane.id)
        self.assertIn(sketch.id, graph.results)
        self.assertAlmostEqual(sketch.parameters['entities'][0]['radius'], 76.2)

    def test_dxf_does_not_silently_omit_referenced_drawings(self):
        source = self.root / 'linked.dxf'
        drawing = ezdxf.new()
        drawing.add_xref_def('../other.dxf', 'Other')
        drawing.modelspace().add_blockref('Other', (0, 0))
        drawing.modelspace().add_line((1, 2), (3, 4))
        drawing.saveas(source)
        with self.assertRaisesRegex(ValueError, 'Linked DXF'):
            convert(source, self.target)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_invalid_or_linked_input_never_publishes_a_project(self):
        self.assertEqual(SUPPORTED, {'.step', '.stp', '.iges', '.igs', '.obj', '.stl', '.3mf', '.dxf'})
        source = self.root / 'linked.3mf'
        _write_3mf(source, mode='External')
        with self.assertRaisesRegex(ValueError, 'External'):
            convert(source, self.target)
        for suffix, payload in [('.obj', b'v 0 0 0\nf 1 2 3\n'), ('.pdf', _OBJ), ('.step', b'bad'),
                                ('.dxf', b'bad'), ('.iges', b'bad'), ('.stl', b'')]:
            source = self.root / ('bad' + suffix)
            source.write_bytes(payload)
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                convert(source, self.target)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_wrong_solid_in_a_readable_snapshot_is_not_published(self):
        source = self.root / 'part.step'
        self.assertTrue(cad.export_step(cad.Box(1, 2, 3), source))

        def altered_snapshot(path, part, undo, redo, **kwargs):
            save_snapshot(path, cad.Box(3, 4, 5), undo, redo, **kwargs)

        with patch('UI.model.fusion_geometry.save_snapshot', side_effect=altered_snapshot):
            with self.assertRaisesRegex(ValueError, 'solid bodies changed'):
                convert(source, self.target)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_never_overwrites_an_existing_or_concurrently_created_file(self):
        source = self.root / 'part.obj'
        source.write_bytes(_OBJ)

        def race(*args, **kwargs):
            save_snapshot(*args, **kwargs)
            self.target.write_bytes(b'other project')

        with patch('UI.model.fusion_geometry.save_snapshot', side_effect=race):
            with self.assertRaises(FileExistsError):
                convert(source, self.target)
        with self.assertRaises(FileExistsError):
            convert(source, self.target)
        self.assertEqual(self.target.read_bytes(), b'other project')
        self.assertEqual(list(self.output.iterdir()), [self.target])
        self.assertEqual(source.read_bytes(), _OBJ)

"""Read local STEP files with XCAF while the geometry process loads its libraries.

This entry point deliberately has no build123d, Qt, NumPy or VTK dependencies.
The caller still validates the exact solid before meshing or installing a tab.
"""
import json
from pathlib import Path
import sys
import unicodedata

from OCP.BinTools import BinTools, BinTools_FormatVersion
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Builder
from OCP.BRepBndLib import BRepBndLib
from OCP.IFSelect import IFSelect_RetDone
from OCP.Quantity import Quantity_ColorRGBA
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.TCollection import TCollection_AsciiString, TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_Label, TDF_LabelSequence
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Compound
from OCP.XCAFDoc import XCAFDoc_ColorCurv, XCAFDoc_ColorGen, XCAFDoc_ColorSurf, XCAFDoc_DocumentTool


def _label_name(label):
    attribute = TDataStd_Name()
    if not label.FindAttribute(TDataStd_Name.GetID_s(), attribute):
        return ''
    text = TCollection_AsciiString(attribute.Get()).ToCString()
    return ''.join('_' if c in ' .()' else c for c in text if not unicodedata.category(c).startswith('C'))


def _color(tool, shape):
    value = Quantity_ColorRGBA()
    for channel in (XCAFDoc_ColorCurv, XCAFDoc_ColorGen, XCAFDoc_ColorSurf):
        if tool.GetColor(shape, channel, value):
            rgb = value.GetRGB()
            return [rgb.Red(), rgb.Green(), rgb.Blue(), value.Alpha()]
    return None


def _appearance(tool, shape):
    # Match the ordinary importer's choice of the largest colored face.
    color = _color(tool, shape)
    if color is not None:
        return color
    extent = -1.
    faces = TopExp_Explorer(shape, TopAbs_FACE)
    while faces.More():
        face = faces.Current()
        candidate = _color(tool, face)
        if candidate is not None:
            bounds = Bnd_Box()
            BRepBndLib.Add_s(face, bounds)
            if bounds.SquareExtent() > extent:
                extent, color = bounds.SquareExtent(), candidate
        faces.Next()
    return color


def _group(items):
    result = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(result)
    for child, _ in items:
        builder.Add(result, child)
    return result


def read_source(path):
    document = TDocStd_Document(TCollection_ExtendedString('XCAF'))
    shapes = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    colors = XCAFDoc_DocumentTool.ColorTool_s(document.Main())
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    reader.SetColorMode(True)
    reader.SetLayerMode(True)
    if reader.ReadFile(str(path)) != IFSelect_RetDone or not reader.Transfer(document):
        raise ValueError('Unable to read the STEP file.')

    def visit(occurrence, inherited=None):
        definition = occurrence
        if shapes.IsReference_s(occurrence):
            definition = TDF_Label()
            if not shapes.GetReferredShape_s(occurrence, definition):
                raise ValueError('Missing STEP component.')
        shape = shapes.GetShape_s(definition)
        if shape.IsNull():
            raise ValueError('Empty STEP shape.')
        color = _appearance(colors, shape) or inherited
        children = []
        if shapes.IsAssembly_s(definition):
            entries = TDF_LabelSequence()
            shapes.GetComponents_s(definition, entries)
            children = [visit(entries.Value(i), color) for i in range(1, entries.Length() + 1)]
            shape = _group(children)
        shape.Move(shapes.GetLocation_s(occurrence))
        return shape, [_label_name(definition), color, [row for _, row in children]]

    labels = TDF_LabelSequence()
    shapes.GetFreeShapes(labels)
    roots = [visit(labels.Value(i)) for i in range(1, labels.Length() + 1)]
    if not roots:
        raise ValueError('Empty STEP document.')
    # Joining the free shapes marks children as belonging to a compound
    # (TopoDS Free flag), even when the single root is then unwrapped.
    compound = _group(roots)
    if len(roots) == 1:
        return roots[0]
    return compound, ['', None, [row for _, row in roots]]


def stage_source():
    path, folder = json.loads(sys.stdin.buffer.readline())
    shape, labels = read_source(path)
    folder = Path(folder)
    if not BinTools.Write_s(shape, str(folder / 'result.bin'), False, False,
                            BinTools_FormatVersion.BinTools_FormatVersion_CURRENT):
        raise ValueError('Could not transfer the solid.')
    (folder / 'labels.json').write_text(json.dumps(labels, allow_nan=False), encoding='utf-8')

"""Read reviewed STEP bytes without XCAF or access to referenced documents."""
from io import BytesIO
import json
from pathlib import Path
import sys

from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepTools import BRepTools
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_SOLID
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedMapOfShape


MAX_SHARED_STEP_BYTES = 32 * 1024 * 1024
MAX_SHARED_STEP_SOLIDS = 128


def reviewed_brep(raw):
    reader = STEPControl_Reader()
    if len(raw) > MAX_SHARED_STEP_BYTES or reader.ReadStream('reviewed.step', BytesIO(raw)) != IFSelect_RetDone:
        raise ValueError('Unable to read the STEP file.')
    roots = reader.NbRootsForTransfer()
    if not 0 < roots <= MAX_SHARED_STEP_SOLIDS or reader.TransferRoots() != roots:
        raise ValueError('The STEP file does not contain valid solid geometry.')
    shape = reader.OneShape()
    if shape.IsNull():
        raise ValueError('The STEP file does not contain valid solid geometry.')
    solids = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_SOLID, solids)
    count = solids.Extent()
    if not 1 <= count <= MAX_SHARED_STEP_SOLIDS or not BRepCheck_Analyzer(shape, True, True).IsValid():
        raise ValueError('A shared STEP import supports up to 128 valid solid bodies.')
    # Use the same stream writer as snapshot._write_shape directly on
    # the freshly reviewed shape. An extra BREP round trip can change the
    # last digits of an instance transform before its feature is saved.
    output = BytesIO()
    if BRepTools.Write_s(shape, output) is False:
        raise ValueError('Unable to serialize solid geometry.')
    return output.getvalue(), count


def stage_stream():
    # The helper receives only the private job directory. Its input is a
    # byte-for-byte copy already checked by capture_shared_external.
    folder = Path(json.loads(sys.stdin.buffer.readline()))
    with (folder / 'reviewed.step').open('rb') as stream:
        data, count = reviewed_brep(stream.read(MAX_SHARED_STEP_BYTES + 1))
    with (folder / 'stream.bin').open('wb') as output:
        output.write(bytes([count]))
        output.write(data)

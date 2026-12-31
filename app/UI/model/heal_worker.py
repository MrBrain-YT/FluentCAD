"""Isolated OCCT defeaturing. Only one solid and its selection cross the pipe."""
from io import BytesIO
from pathlib import Path
from struct import Struct
from tempfile import NamedTemporaryFile

from OCP.BinTools import BinTools, BinTools_FormatVersion
from OCP.BOPAlgo import BOPAlgo_RemoveFeatures
from OCP.BRep import BRep_Builder
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
from OCP.TopoDS import TopoDS_Compound, TopoDS_Iterator, TopoDS_Shape


PIPE_MARKER = 'worker.pipe'
HEADER = Struct('!QQ')  # request number and binary B-rep size, in both directions


class CannotHeal(ValueError):
    """A valid request that OCCT could not solve, distinct from a broken worker."""


def encode(shape):
    stream = BytesIO()
    # Display triangulation and normals are unnecessary for defeaturing.
    BinTools.Write_s(shape, stream, False, False, BinTools_FormatVersion.BinTools_FormatVersion_CURRENT)
    return stream.getvalue()


def decode(data, folder=None):
    shape = TopoDS_Shape()
    # OCP 7.8's BytesIO reader can seek to the wrong offset across buffer
    # boundaries on larger solids. Use OCCT's native file reader on both ends.
    with NamedTemporaryFile(dir=folder, delete_on_close=False) as source:
        source.write(data)
        source.close()
        if not BinTools.Read_s(shape, source.name) or shape.IsNull():
            raise ValueError('Missing native shape.')
    return shape


def request(stock, selected):
    # One compound preserves shared TShapes. Independent files or re-picking
    # by face number after a round trip can designate a different face.
    builder = BRep_Builder()
    group = TopoDS_Compound()
    builder.MakeCompound(group)
    builder.Add(group, stock)
    for face in selected:
        builder.Add(group, face)
    return encode(group)


def remove_features(stock, selected):
    builder = BOPAlgo_RemoveFeatures()
    builder.SetShape(stock)
    builder.SetToFillHistory(True)
    for face in selected:
        builder.AddFaceToRemove(face)
    builder.Perform()
    if (builder.HasErrors() or builder.HasWarnings() or builder.Shape().IsNull()
            or not all(builder.IsDeleted(face) for face in selected)):
        raise CannotHeal('The selected faces could not all be removed and healed.')
    return builder.Shape()


def solve(data, folder=None):
    group = decode(data, folder)
    it = TopoDS_Iterator(group)
    shapes = []
    while it.More():
        shapes.append(it.Value())
        it.Next()
    if (len(shapes) < 2 or shapes[0].ShapeType() != TopAbs_SOLID
            or any(face.ShapeType() != TopAbs_FACE for face in shapes[1:])):
        raise ValueError('Invalid native selection.')
    result = remove_features(shapes[0], shapes[1:])
    if not BRepCheck_Analyzer(result).IsValid():
        raise CannotHeal('Invalid native healing result.')
    return encode(result)


def _read_exact(channel, size):
    data = bytearray()
    while len(data) < size:
        if not channel.bytesAvailable() and not channel.waitForReadyRead(-1):
            raise EOFError
        chunk = bytes(channel.read(size - len(data)))
        if not chunk:
            raise EOFError
        data.extend(chunk)
    return bytes(data)


def _serve(name, folder):
    # A local named pipe on Windows. The windowed executable has no Python
    # standard streams. Blocking waits are confined to this child process.
    from PySide6 import QtCore, QtNetwork

    app = QtCore.QCoreApplication.instance() or QtCore.QCoreApplication([])
    channel = QtNetwork.QLocalSocket()
    channel.connectToServer(name)
    if not channel.waitForConnected(5000):
        return 1
    while True:
        try:
            number, size = HEADER.unpack(_read_exact(channel, HEADER.size))
            result = solve(_read_exact(channel, size), folder)
        except CannotHeal:
            # An empty reply to this request means the selection is impossible.
            # Retain the loaded kernel for the next pick.
            result = b''
        except EOFError:
            return 0
        packet = HEADER.pack(number, len(result)) + result
        if channel.write(packet) != len(packet):
            return 1
        while channel.bytesToWrite():
            if not channel.waitForBytesWritten(15000):
                return 1
        del packet, result


def run_worker(folder):
    root = Path(folder)
    try:
        marker = root / PIPE_MARKER
        if marker.is_file():
            return _serve(marker.read_text(encoding='ascii'), root)
        # Preserve the original --heal-body <folder> one-shot protocol.
        result = solve((root / 'input.brep').read_bytes())
        with (root / 'result.brep').open('xb') as output:
            output.write(result)
    except Exception:
        return 1
    return 0


if __name__ == '__main__':
    import sys
    raise SystemExit(run_worker(sys.argv[1]))

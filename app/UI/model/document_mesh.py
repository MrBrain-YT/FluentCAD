"""Finite, bounded triangle meshes separate from OpenCascade solids and history."""

from dataclasses import dataclass
import io
from pathlib import Path
import re
import struct
from uuid import uuid4

import numpy as np

from UI.model.document_units import LENGTH_UNITS
from UI.model.mesh_3mf import read_3mf_geometry
from UI.model.mesh_attachment import MeshAttachment

MAX_MESHES = 24
MAX_TRIANGLES = 500_000
MAX_POINTS = MAX_TRIANGLES * 3
MAX_INPUT_BYTES = 32 * 1024 * 1024
MAX_MESH_BYTES = 64 * 1024 * 1024
_MAX_COORDINATE = 1e9
_MAX_LINE_BYTES = 16_384
_ID = re.compile(r'[0-9a-f]{32}', re.ASCII)
_HEADER = struct.Struct('<II')
_STL_RECORD = np.dtype([('normal', '<f4', (3,)), ('points', '<f4', (3, 3)), ('flags', '<u2')])


@dataclass(frozen=True)
class TriangleGeometry:
    coordinates: bytes  # float64 xyz triples in millimeters
    indices: bytes      # uint32 face-index triples

    def __post_init__(self):
        if (type(self.coordinates) is not bytes or type(self.indices) is not bytes
                or len(self.coordinates) % 24 or len(self.indices) % 12
                or not 1 <= self.point_count <= MAX_POINTS
                or not 1 <= self.triangle_count <= MAX_TRIANGLES):
            raise ValueError('The mesh is empty or exceeds the supported geometry limits.')
        if int(self.faces.max()) >= self.point_count:
            raise ValueError('The mesh contains an invalid vertex index.')
        points = self.points
        if not np.all(np.isfinite(points)) or (np.abs(points) > _MAX_COORDINATE).any():
            raise ValueError('The mesh coordinates must be finite and in range.')
        faces = self.faces
        if ((faces[:, 0] == faces[:, 1]) | (faces[:, 1] == faces[:, 2]) | (faces[:, 0] == faces[:, 2])).any():
            raise ValueError('The mesh contains a degenerate triangle.')

    @property
    def point_count(self):
        return len(self.coordinates) // 24

    @property
    def triangle_count(self):
        return len(self.indices) // 12

    @property
    def points(self):
        return np.frombuffer(self.coordinates, dtype='<f8').reshape(-1, 3)

    @property
    def faces(self):
        return np.frombuffer(self.indices, dtype='<u4').reshape(-1, 3)

    @property
    def byte_size(self):
        return len(self.coordinates) + len(self.indices)

    def pack(self):
        return _HEADER.pack(self.point_count, self.triangle_count) + self.coordinates + self.indices

    @classmethod
    def unpack(cls, data):
        if len(data) < _HEADER.size:
            raise ValueError('Invalid mesh geometry in snapshot.')
        vertices, triangles = _HEADER.unpack_from(data)
        split = _HEADER.size + vertices * 24
        if (not 1 <= vertices <= MAX_POINTS or not 1 <= triangles <= MAX_TRIANGLES
                or split + triangles * 12 != len(data)):
            raise ValueError('Invalid mesh geometry in snapshot.')
        return cls(data[_HEADER.size:split], data[split:])


@dataclass(frozen=True)
class MeshBody:
    identity: str
    name: str
    geometry: TriangleGeometry
    visible: bool = True
    face_groups: bytes = b''
    attachment: MeshAttachment | None = None

    def __post_init__(self):
        if self.attachment is not None and not isinstance(self.attachment, MeshAttachment):
            raise ValueError('Invalid native mesh component attachment.')
        _validate_metadata(self.metadata())
        if not isinstance(self.geometry, TriangleGeometry) or type(self.face_groups) is not bytes:
            raise ValueError('Invalid mesh body.')
        if self.face_groups:
            if len(self.face_groups) != self.geometry.triangle_count * 4:
                raise ValueError('Invalid mesh face groups.')
            labels = self.group_labels
            if (int(labels.max()) >= len(labels) or not np.bincount(labels).all()):
                raise ValueError('Invalid mesh face groups.')

    def metadata(self):
        data = {'id': self.identity, 'name': self.name, 'visible': self.visible}
        if self.face_groups:
            data['has_face_groups'] = True
        if self.attachment is not None:
            data['attachment'] = self.attachment.to_payload()
        return data

    @property
    def group_labels(self):
        return np.frombuffer(self.face_groups, dtype='<u4')

    @property
    def group_count(self):
        return int(self.group_labels.max()) + 1 if self.face_groups else 0

    @property
    def byte_size(self):
        return self.geometry.byte_size + len(self.face_groups)

    @property
    def entry(self):
        return mesh_entry(self.identity)


def mesh_entry(identity):
    return f'meshes/{identity}.bin'


def mesh_group_entry(identity):
    return f'mesh-groups/{identity}.bin'


def _validate_metadata(item):
    fields = {'id', 'name', 'visible'}
    if (not isinstance(item, dict) or not fields <= item.keys() <= fields | {'has_face_groups', 'attachment'}
            or ('has_face_groups' in item and item['has_face_groups'] is not True)
            or not isinstance(item['id'], str) or _ID.fullmatch(item['id']) is None
            or not isinstance(item['name'], str) or not item['name'].strip() or len(item['name']) > 120
            or not item['name'].isprintable() or type(item['visible']) is not bool):
        raise ValueError('Invalid mesh body metadata.')
    if 'attachment' in item:
        MeshAttachment.from_payload(item['attachment'])


def mesh_manifest(value):
    if not isinstance(value, list) or len(value) > MAX_MESHES:
        raise ValueError('Invalid mesh bodies in snapshot.')
    seen = set()
    for entry in value:
        _validate_metadata(entry)
        if entry['id'] in seen:
            raise ValueError('Duplicate mesh body identity.')
        seen.add(entry['id'])
    return value


def mesh_document(meshes):
    meshes = tuple(meshes)
    if (len(meshes) > MAX_MESHES or not all(isinstance(item, MeshBody) for item in meshes)
            or len({item.identity for item in meshes}) != len(meshes)
            or sum(item.byte_size for item in meshes) > MAX_MESH_BYTES):
        raise ValueError('The document has too many mesh bodies or exceeds the mesh data limit.')
    return meshes


def _lines(data):
    stream = io.BytesIO(data)
    while line := stream.readline(_MAX_LINE_BYTES + 1):
        if len(line) > _MAX_LINE_BYTES:
            raise ValueError('A source mesh line exceeds the supported length.')
        values = line.split(b'#', 1)[0].split()
        if values:
            yield values


def _vertex(values):
    coords = tuple(map(float, values))
    if len(coords) != 3 or not np.isfinite(coords).all() or max(map(abs, coords)) > _MAX_COORDINATE:
        raise ValueError('The mesh has an invalid vertex coordinate.')
    return coords


def _stl(data):
    if len(data) >= 84:
        count = struct.unpack_from('<I', data, 80)[0]
        if len(data) == 84 + 50 * count:
            if not 1 <= count <= MAX_TRIANGLES:
                raise ValueError('The STL exceeds the supported triangle count.')
            return np.frombuffer(data, dtype=_STL_RECORD, count=count, offset=84)['points'].reshape(-1, 3)
    triangles, facet = [], None
    opened = ended = False
    for tokens in _lines(data):
        tag = tokens[0].lower()
        if tag == b'solid' and not opened:
            opened = True
        elif opened:
            if tag == b'facet' and facet is None:
                facet = []
            elif tag == b'vertex' and facet is not None and len(facet) < 3:
                facet.append(_vertex(tokens[1:]))
            elif tag == b'endfacet' and facet is not None and len(facet) == 3:
                triangles.extend(facet)
                facet = None
                if len(triangles) > 3 * MAX_TRIANGLES:
                    raise ValueError('The STL exceeds the supported triangle count.')
            elif tag in (b'outer', b'endloop') and facet is not None:
                continue
            elif tag == b'endsolid' and facet is None:
                opened = False
                ended = True
            else:
                raise ValueError('Malformed ASCII STL geometry.')
        else:
            raise ValueError('Invalid or truncated STL file.')
    if not triangles or opened or not ended:
        raise ValueError('Invalid or empty STL file.')
    return np.asarray(triangles, dtype=float)


def _convex_polygon(points, face):
    vertices = np.asarray([points[index] for index in face], dtype=float)
    relative = vertices - vertices[0]
    normal = np.cross(relative[1], relative[2])
    norm = np.linalg.norm(normal)
    scale = np.linalg.norm(relative, axis=1).max()
    if not norm or (abs(relative @ (normal / norm)) > scale * 1e-8).any():
        raise ValueError('OBJ polygons must be planar and convex. Triangulate the source polygons first.')
    unit = normal / norm
    for index in range(len(face)):
        following = (index + 1) % len(face)
        cross = np.cross(vertices[following] - vertices[index], vertices - vertices[index]) @ unit
        cross[[index, following]] = np.inf
        if (cross <= scale * scale * 1e-12).any():
            raise ValueError('OBJ polygons must be planar and convex. Triangulate the source polygons first.')


def _obj(data):
    points, faces, labels = [], [], []
    default = (b'default',)
    active = default
    groups = {default: 0}
    for tokens in _lines(data):
        comment = next((i for i, token in enumerate(tokens) if token.startswith(b'#')), len(tokens))
        tokens = tokens[:comment]
        if not tokens:
            continue
        tag = tokens[0]
        if tag == b'v':
            if len(tokens) != 4:
                raise ValueError('Only Cartesian OBJ vertices (v x y z) are supported.')
            if len(points) >= MAX_POINTS:
                raise ValueError('The OBJ exceeds the supported vertex count.')
            points.append(_vertex(tokens[1:]))
        elif tag == b'g':
            names = tokens[1:]
            if len(names) > 32 or any(len(name) > 128 for name in names):
                raise ValueError('OBJ group names exceed the supported limits.')
            # The set of simultaneous OBJ group names is one indexed label;
            # repeated or differently ordered declarations remain equivalent.
            active = tuple(sorted(set(names))) or default
        elif tag == b'f':
            if not 4 <= len(tokens) <= 65:
                raise ValueError('An OBJ face must contain 3 to 64 vertices.')
            if len(faces) + len(tokens) - 3 > MAX_TRIANGLES:
                raise ValueError('The OBJ exceeds the supported triangle count.')
            face = []
            for token in tokens[1:]:
                # Texture / normal indices are deliberately unused; never
                # open mtllib, image textures, external files or includes.
                index = int(token.split(b'/', 1)[0])
                resolved = index - 1 if index > 0 else len(points) + index
                if index == 0 or not 0 <= resolved < len(points):
                    raise ValueError('The OBJ contains an invalid vertex index.')
                face.append(resolved)
            if len(set(face)) != len(face):
                raise ValueError('The OBJ contains a repeated polygon vertex.')
            if len(face) > 3:
                _convex_polygon(points, face)
            faces.extend((face[0], face[i], face[i + 1]) for i in range(1, len(face) - 1))
            labels.extend([groups.setdefault(active, len(groups))] * (len(face) - 2))
        # Other records, including every external reference, remain ignored.
    if not points or not faces:
        raise ValueError('The OBJ does not contain polygonal geometry.')
    # Use stable lexical order of the group sets, not first triangle order.
    rank = np.empty(len(groups), dtype='<u4')
    for ordinal, names in enumerate(sorted(groups)):
        rank[groups[names]] = ordinal
    return (np.asarray(points, dtype=float), np.asarray(faces, dtype='<u4'),
            rank[np.asarray(labels, dtype='<u4')], rank[0])


def read_mesh(path, *, units='mm', center=False, ground=False, group_colors=False):
    """Read bounded STL, OBJ or 3MF, in world-space millimeters."""
    path = Path(path)
    if path.suffix.casefold() not in ('.stl', '.obj', '.3mf'):
        raise ValueError('Choose an STL, OBJ, or 3MF mesh file.')
    with path.open('rb') as stream:
        data = stream.read(MAX_INPUT_BYTES + 1)
    return read_mesh_data(data, path.name, units=units, center=center, ground=ground, group_colors=group_colors)


def read_mesh_data(data, filename, *, units='mm', center=False, ground=False, group_colors=False):
    """Decode reviewed bytes without following accompanying external files."""
    path = Path(filename)
    suffix = path.suffix.casefold()
    if suffix not in ('.stl', '.obj', '.3mf'):
        raise ValueError('Choose an STL, OBJ, or 3MF mesh file.')
    if type(group_colors) is not bool:
        raise ValueError('Choose valid 3MF face group options.')
    if suffix != '.3mf' and units not in LENGTH_UNITS:
        raise ValueError('Choose valid source mesh units.')
    if type(center) is bool:  # Existing callers: True meant the XY footprint only.
        center = 'xy' if center else 'source'
    if type(center) is not str or center not in ('source', 'xy', 'xyz') or type(ground) is not bool:
        raise ValueError('Choose a supported mesh placement.')
    if not isinstance(data, bytes) or len(data) > MAX_INPUT_BYTES:
        raise ValueError('The mesh file is larger than 32 MiB.')
    labels, default_group = None, None
    if suffix == '.stl':
        points = _stl(data)
        if not np.isfinite(points).all() or (np.abs(points) > _MAX_COORDINATE).any():
            raise ValueError('The mesh coordinates must be finite and in range.')
        points, inverse = np.unique(points, axis=0, return_inverse=True)
        faces = np.asarray(inverse.reshape(-1, 3), dtype='<u4')
    elif suffix == '.obj':
        points, faces, labels, default_group = _obj(data)
    else:
        result = read_3mf_geometry(data, point_limit=MAX_POINTS, triangle_limit=MAX_TRIANGLES,
                                   with_groups=group_colors)
        points, faces = result[:2]
        if group_colors:
            labels, default_group = result[2], 0
    points = np.asarray(points, dtype='<f8')
    if suffix != '.3mf':
        points *= LENGTH_UNITS[units]
    # Bound and place only the vertices actually used by triangles.
    triangle = points[faces]
    normals = np.cross(triangle[:, 1] - triangle[:, 0], triangle[:, 2] - triangle[:, 0])
    keep = np.any(normals != 0., axis=1)
    faces = faces[keep]
    face_groups = b''
    if labels is not None and np.any((retained_labels := labels[keep]) != default_group):
        _, remapped = np.unique(retained_labels, return_inverse=True)
        face_groups = remapped.astype('<u4', copy=False).tobytes()
    if not len(faces):
        raise ValueError('The mesh does not contain any non-degenerate triangles.')
    used, remap = np.unique(faces, return_inverse=True)
    points = points[used]
    faces = np.asarray(remap.reshape(-1, 3), dtype='<u4')
    if center != 'source':
        # Ground overrides only Z, so avoid an unnecessary round trip through
        # a centered altitude when the mesh is going directly on the floor.
        axes = 3 if center == 'xyz' and not ground else 2
        placed = points[:, :axes]
        placed -= .5 * (placed.min(axis=0) + placed.max(axis=0))
    if ground:
        points[:, 2] -= points[:, 2].min()
    geometry = TriangleGeometry(points.astype('<f8', copy=False).tobytes(), faces.tobytes())
    name = ''.join(char for char in path.stem if char.isprintable()).strip()[:120] or 'Imported Mesh'
    return MeshBody(uuid4().hex, name, geometry, face_groups=face_groups)

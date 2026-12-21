"""Bounded core 3MF geometry and optional flat material partitions.

Units, object/build semantics and row-vector transforms are defined by
https://3mf.io/spec/core-v1-3-0/. Nothing is extracted or fetched.
"""

import io
from math import isfinite
from pathlib import PurePosixPath
import re
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET
import zipfile
import zlib

import numpy as np


_CORE = '{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}'
_MATERIAL = '{http://schemas.microsoft.com/3dmanufacturing/material/2015/02}'
_RELS = '{http://schemas.openxmlformats.org/package/2006/relationships}'
_START_PART = 'http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel'
_UNITS = {'micron': .001, 'millimeter': 1., 'centimeter': 10.,
          'inch': 25.4, 'foot': 304.8, 'meter': 1000.}
_MAX_ENTRIES = 256
_MAX_EXPANDED = 128 * 1024 * 1024
_MAX_MODEL_BYTES = 24 * 1024 * 1024
_MAX_RELS_BYTES = 64 * 1024
_MAX_RESOURCES = 4096
_MAX_INSTANCES = 8192
_MAX_DEPTH = 32
_MAX_NUMBER = 1e9
_INDEX = re.compile(r'[0-9]{1,10}', re.ASCII)
_COLOR = re.compile(r'#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?', re.ASCII)
_MAX_PROPERTY_VALUES = 32_768


def _archive_name(name):
    if (not name or len(name) > 1024 or not name.isprintable()
            or any(mark in name for mark in '\\:#?')
            or any(part in ('', '.', '..') for part in name.split('/'))):
        raise ValueError('Unsafe 3MF package path.')
    return name


def _target_parts(raw, base):
    if raw != raw.strip() or not raw.isprintable():
        raise ValueError('Unsafe 3MF relationship.')
    uri = urlsplit(raw)
    if uri.scheme or uri.netloc or uri.query or uri.fragment:
        raise ValueError('External 3MF relationships are not supported.')
    suffix = uri.path
    absolute = suffix.startswith('/')
    candidate = suffix[1:] if absolute else suffix
    decoded = unquote(candidate, encoding='utf-8', errors='strict')
    for name in (candidate, decoded):
        _archive_name(name)
    if candidate.count('/') != decoded.count('/'):
        raise ValueError('Unsafe encoded 3MF package path.')
    return tuple(dict.fromkeys((f'{base}/{name}' if base and not absolute else name)
                               for name in (candidate, decoded)))


def _xml(archive, name, maximum):
    info = archive.getinfo(name)
    if info.file_size > maximum or info.flag_bits & 1:
        raise ValueError('3MF XML is larger than supported or encrypted.')
    # UTF-8 is required by 3MF. Reject DTDs/entities before ElementTree so
    # expansion cannot amplify the bounded ZIP data, even internally.
    data = archive.read(info).decode('utf-8-sig')
    if re.search(r'<!\s*(?:DOCTYPE|ENTITY)', data, re.IGNORECASE):
        raise ValueError('3MF XML declarations may not define a DTD or entities.')
    return ET.fromstring(data)


def _relationships(archive, name, base, names):
    root = _xml(archive, name, _MAX_RELS_BYTES)
    if root.tag != _RELS + 'Relationships':
        raise ValueError('Invalid 3MF package relationships.')
    for relation in root:
        if relation.tag != _RELS + 'Relationship':
            raise ValueError('Invalid 3MF relationship.')
        if relation.get('TargetMode', 'Internal') != 'Internal':
            raise ValueError('External 3MF relationships are not supported.')
        candidates = _target_parts(relation.attrib['Target'], base)
        matched = tuple(path for path in candidates if path in names)
        if len(matched) > 1:
            raise ValueError('Ambiguous 3MF package relationship.')
        yield relation.attrib.get('Type'), matched[0] if matched else None


def _model_root(archive):
    entries = archive.infolist()
    if (len(entries) > _MAX_ENTRIES or sum(entry.file_size for entry in entries) > _MAX_EXPANDED
            or len({entry.filename.casefold() for entry in entries}) != len(entries)):
        raise ValueError('3MF package exceeds the archive limits or contains duplicate entries.')
    names = set()
    for entry in entries:
        name = _archive_name(entry.filename[:-1] if entry.is_dir() else entry.filename)
        if not entry.is_dir():
            if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise ValueError('Unsupported compression in 3MF package.')
            names.add(name)
    roots = [path for role, path in _relationships(archive, '_rels/.rels', '', names)
             if role == _START_PART]
    if len(roots) != 1 or roots[0] is None or not roots[0].lower().endswith('.model'):
        raise ValueError('3MF package must reference one internal model part.')
    root_path = PurePosixPath(roots[0])
    rel_path = str(root_path.parent / '_rels' / (root_path.name + '.rels'))
    if rel_path in names:
        for role, path in _relationships(archive, rel_path,
                                         str(root_path.parent) if str(root_path.parent) != '.' else '', names):
            if role == _START_PART or path and path.lower().endswith('.model'):
                raise ValueError('Multi-part 3MF model links are not supported.')
    model = _xml(archive, str(root_path), _MAX_MODEL_BYTES)
    if model.tag != _CORE + 'model':
        raise ValueError('Only the core 3MF model namespace is supported.')
    if model.get('requiredextensions', '').strip():
        raise ValueError('This 3MF requires unsupported model extensions.')
    for element in model.iter():
        for key, path in element.attrib.items():
            if key.rsplit('}', 1)[-1] == 'path':
                _target_parts(path, '')
    return model


def _index(text, *, positive=False):
    if _INDEX.fullmatch(text) is None:
        raise ValueError('Invalid 3MF object or triangle index.')
    value = int(text)
    if positive and not value:
        raise ValueError('Invalid 3MF resource ID.')
    return value


def _numbers(values, count):
    if len(values) != count or any(len(value) > 128 for value in values):
        raise ValueError('Invalid 3MF coordinate or transform.')
    values = tuple(map(float, values))
    if not all(isfinite(value) and abs(value) <= _MAX_NUMBER for value in values):
        raise ValueError('3MF coordinates and transforms must be finite and in range.')
    return values


def _transform(element):
    if any(key.rsplit('}', 1)[-1] == 'path' for key in element.attrib):
        raise ValueError('Linked 3MF components and build items are not supported.')
    result = np.eye(4)
    if (text := element.get('transform')) is not None:
        result[:, :3] = np.asarray(_numbers(text.split(maxsplit=12), 12)).reshape(4, 3)
        if not np.linalg.det(result[:3, :3]):
            raise ValueError('A 3MF placement transform is singular.')
    return result


def _property_tables(resources):
    recognized = {_CORE + 'basematerials': (_CORE + 'base', 'displaycolor'),
                  _MATERIAL + 'colorgroup': (_MATERIAL + 'color', 'color')}
    tables, values_seen = {}, 0
    for node in resources:
        if node.tag not in recognized or 'id' not in node.attrib:
            continue
        tag, attribute = recognized[node.tag]
        if (not len(node) or values_seen + len(node) > _MAX_PROPERTY_VALUES
                or any(child.tag != tag or not _COLOR.fullmatch(child.get(attribute, '')) for child in node)):
            # An unsupported/invalid paint resource is not a geometry error
            # and is never dereferenced or treated as a valid group.
            continue
        identity = _index(node.attrib['id'], positive=True)
        tables[identity] = len(node)
        values_seen += len(node)
    return tables


def _flat_triangle_properties(node, triangle_nodes, tables):
    rows = np.zeros(len(triangle_nodes), dtype=np.int64)
    default_pid, default_index = node.get('pid'), node.get('pindex')
    for index, triangle in enumerate(triangle_nodes):
        try:
            raw_id = triangle.get('pid', default_pid)
            if raw_id is None or (pid := _index(raw_id, positive=True)) not in tables:
                continue
            raw_index = triangle.get('p1', default_index)
            if raw_index is None:
                continue
            first = _index(raw_index)
            if first >= tables[pid] or any(_index(triangle.get(key, raw_index)) != first for key in ('p2', 'p3')):
                continue
        except ValueError:
            continue
        # A nonzero integer key keeps resources distinct even when their
        # swatch colors coincide. Zero is reserved for ungrouped triangles.
        rows[index] = (pid << 16) + first + 1
    return rows


def _resources(model, point_limit, triangle_limit, with_groups):
    [resources] = model.findall(_CORE + 'resources')
    props = _property_tables(resources) if with_groups else {}
    objects = {}
    all_ids = set()
    points_used = triangles_used = 0
    for node in resources:
        if 'id' in node.attrib:
            identity = _index(node.attrib['id'], positive=True)
            if identity in all_ids or len(all_ids) >= _MAX_RESOURCES:
                raise ValueError('Duplicate 3MF IDs or too many resources.')
            all_ids.add(identity)
        if node.tag != _CORE + 'object':
            continue
        identity = _index(node.attrib['id'], positive=True)
        meshes, components = node.findall(_CORE + 'mesh'), node.findall(_CORE + 'components')
        if len(meshes) + len(components) != 1:
            raise ValueError('A 3MF object must contain one mesh or component list.')
        if meshes:
            [vertex_nodes] = meshes[0].findall(_CORE + 'vertices')
            [triangle_nodes] = meshes[0].findall(_CORE + 'triangles')
            points_used += len(vertex_nodes)
            triangles_used += len(triangle_nodes)
            if not len(vertex_nodes) or not len(triangle_nodes) or points_used > point_limit or triangles_used > triangle_limit:
                raise ValueError('The 3MF exceeds the supported geometry limits.')
            points = np.asarray([_numbers([item.attrib[key] for key in ('x', 'y', 'z')], 3)
                                 for item in vertex_nodes if item.tag == _CORE + 'vertex'])
            indices = [[_index(item.attrib[key]) for key in ('v1', 'v2', 'v3')]
                       for item in triangle_nodes if item.tag == _CORE + 'triangle']
            if (len(points) != len(vertex_nodes) or len(indices) != len(triangle_nodes)
                    or any(max(face) >= len(points) for face in indices)):
                raise ValueError('Invalid 3MF mesh or triangle indices.')
            labels = _flat_triangle_properties(node, triangle_nodes, props) if props else None
            objects[identity] = ('mesh', (points, np.asarray(indices, dtype=np.uint32), labels))
        else:
            group = components[0]
            if not 1 <= len(group) <= _MAX_INSTANCES:
                raise ValueError('The 3MF exceeds the supported component limit.')
            spec = [(_index(item.attrib['objectid'], positive=True), _transform(item))
                    for item in group if item.tag == _CORE + 'component']
            if len(spec) != len(group):
                raise ValueError('Invalid 3MF component list.')
            objects[identity] = ('components', spec)
    for kind, data in objects.values():
        if kind == 'components' and any(identity not in objects for identity, _matrix in data):
            raise ValueError('The 3MF contains an unresolved component.')
    return objects


def _geometry(model, point_limit, triangle_limit, with_groups):
    [build] = model.findall(_CORE + 'build')
    if not 1 <= len(build) <= _MAX_INSTANCES:
        raise ValueError('The 3MF has no build items or exceeds the supported limit.')
    unit = _UNITS.get(model.get('unit', 'millimeter'))
    if unit is None:
        raise ValueError('The 3MF uses an unsupported model unit.')
    objects = _resources(model, point_limit, triangle_limit, with_groups)
    points, faces, groups = [], [], []
    point_count = triangle_count = visits = 0

    def append(identity, matrix, ancestry):
        nonlocal point_count, triangle_count, visits
        visits += 1
        if visits > _MAX_INSTANCES or len(ancestry) >= _MAX_DEPTH:
            raise ValueError('The 3MF exceeds the supported component expansion limit.')
        if identity in ancestry:
            raise ValueError('A 3MF component has a circular reference.')
        if identity not in objects:
            raise ValueError('A 3MF build item references an unknown object.')
        kind, data = objects[identity]
        if kind == 'components':
            for child, local in data:
                append(child, local @ matrix, (*ancestry, identity))
            return
        vertices, triangles, labels = data
        if point_count + len(vertices) > point_limit or triangle_count + len(triangles) > triangle_limit:
            raise ValueError('Instanced 3MF geometry exceeds the supported limits.')
        linear, offset = matrix[:3, :3], matrix[3, :3]
        pos = (vertices @ linear + offset) * unit
        if not np.isfinite(pos).all() or (np.abs(pos) > _MAX_NUMBER).any():
            raise ValueError('Transformed 3MF coordinates exceed the supported range.')
        if np.linalg.det(linear) < 0:
            triangles = triangles[:, (0, 2, 1)]
        points.append(pos)
        faces.append(triangles + point_count)
        if with_groups:
            groups.append(labels if labels is not None else np.zeros(len(triangles), dtype=np.int64))
        point_count += len(vertices)
        triangle_count += len(triangles)

    items = build.findall(_CORE + 'item')
    if not items:
        raise ValueError('The 3MF does not contain build items.')
    for item in items:
        append(_index(item.attrib['objectid'], positive=True), _transform(item), ())
    geometry = np.concatenate(points), np.concatenate(faces)
    if not with_groups:
        return geometry
    labels = np.concatenate(groups)
    return (*geometry, labels if np.any(labels) else None)


def read_3mf_geometry(data, *, point_limit, triangle_limit, with_groups=False):
    """Return world-space millimeter vertices and triangles of core build items."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            model = _model_root(archive)
        return _geometry(model, point_limit, triangle_limit, with_groups)
    except (zipfile.BadZipFile, ET.ParseError, KeyError, NotImplementedError, OSError, zlib.error) as exc:
        raise ValueError('Invalid or unsupported 3MF mesh package.') from exc

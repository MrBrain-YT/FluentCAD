"""Write native mesh bodies as self-contained, model-only, optional color 3MF."""
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.sax.saxutils import escape, quoteattr
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np

from UI.model.document_mesh import mesh_document
from UI.model.document_mesh_shells import MAX_SHELL_SOURCE_TRIANGLES, orient_closed_shells_copy
from UI.model.mesh_batch_repair import validate_manifold_vertices
from UI.model.mesh_component_document import placed_mesh_export_inputs
from UI.model.slicer_color_3mf import CONTENT_TYPES, CORE, MATERIAL, MODEL_PART, RELATIONS


MAX_3MF_TRIANGLES = 240_000
MAX_GROUPS_PER_OBJECT = 256
_MAX_MODEL_BYTES = 24 * 1024 * 1024
_CHUNK = 8192
_PALETTE = (
    '#79B1E5', '#EF9D7D', '#88C295', '#BEA0E0', '#DBB467', '#68BDC0',
    '#E08BAB', '#A4AEC8', '#BBDA6C', '#B6B06C', '#9CB4D6', '#D6B2A0',
)


@dataclass(frozen=True)
class Native3MF:
    objects: tuple
    triangle_count: int
    painted_groups: int
    flipped_faces: int
    include_groups: bool


def prepare_native_3mf(meshes, *, include_groups=True, cancelled=None):
    if type(include_groups) is not bool:
        raise ValueError('Choose valid 3MF face group options.')
    sources = mesh_document(meshes)
    count = sum(mesh.geometry.triangle_count for mesh in sources)
    if not 4 <= count <= MAX_3MF_TRIANGLES:
        raise ValueError('Export 4–240,000 triangles per 3MF file.')
    stopped = cancelled or (lambda: False)
    reviewed, groups, flipped = [], 0, 0
    for mesh in sources:
        if stopped():
            return None
        if mesh.attachment is not None:
            raise ValueError('Resolve the mesh to its current world position before export.')
        if not 4 <= mesh.geometry.triangle_count <= MAX_SHELL_SOURCE_TRIANGLES:
            raise ValueError('Mesh 3MF export supports 4–50,000 triangles per body.')
        if include_groups and mesh.group_count > MAX_GROUPS_PER_OBJECT:
            raise ValueError('3MF export supports up to 256 painted face groups per body.')
        if not validate_manifold_vertices(mesh.geometry.faces, stopped):
            return None
        oriented = orient_closed_shells_copy(mesh, cancelled=stopped, allow_unchanged=True)
        if oriented is None:
            return None
        geometry, labels = oriented
        flipped += int(np.count_nonzero(np.any(mesh.geometry.faces != geometry.faces, axis=1)))
        colors = labels if include_groups else b''
        groups += mesh.group_count if colors else 0
        reviewed.append(replace(mesh, geometry=geometry, face_groups=colors))
    return None if stopped() else Native3MF(tuple(reviewed), count, groups, flipped, include_groups)


def prepare_placed_3mf(meshes, frames, *, local_owner=None, include_groups=True, cancelled=None):
    reviewed = placed_mesh_export_inputs(meshes, frames, local_owner, cancelled=cancelled)
    return None if reviewed is None else prepare_native_3mf(reviewed, include_groups=include_groups, cancelled=cancelled)


def _group_color(index):
    if index < len(_PALETTE):
        return _PALETTE[index]
    # The color number need not be unique to preserve a group (3MF indexes
    # are distinct); a full-period 24-bit multiplier yields varied swatches.
    return f'#{(index * 0x9E3779 + 0x576FA1) & 0xFFFFFF:06X}'


def _write_model(archive, prepared, title):
    groups = {mesh.identity: index for index, mesh in enumerate(
        (mesh for mesh in prepared.objects if mesh.face_groups), start=1)}
    ids = {mesh.identity: index for index, mesh in enumerate(prepared.objects, start=1 + len(groups))}
    total = 0

    with archive.open(MODEL_PART, 'w') as stream:
        def add(source):
            nonlocal total
            block = source.encode('utf-8')
            total += len(block)
            if total > _MAX_MODEL_BYTES:
                raise ValueError('The 3MF model XML exceeds the supported size.')
            stream.write(block)

        material_namespace = f' xmlns:m="{MATERIAL}"' if groups else ''
        add(f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<model unit="millimeter" xml:lang="en-US" xmlns="{CORE}"{material_namespace}>\n'
            f'<metadata name="Title">{escape(title)}</metadata>'
            '<metadata name="Application">FluentCAD</metadata>\n<resources>\n')
        for mesh in prepared.objects:
            if mesh.identity not in groups:
                continue
            add(f'<m:colorgroup id="{groups[mesh.identity]}">')
            add(''.join(f'<m:color color="{_group_color(index)}"/>' for index in range(mesh.group_count)))
            add('</m:colorgroup>\n')
        for mesh in prepared.objects:
            color_id = groups.get(mesh.identity)
            prop = f' pid="{color_id}" pindex="0"' if color_id is not None else ''
            add(f'<object id="{ids[mesh.identity]}" type="model" name={quoteattr(mesh.name)}{prop}><mesh><vertices>\n')
            geometry = mesh.geometry
            for begin in range(0, geometry.point_count, _CHUNK):
                points = geometry.points[begin:begin + _CHUNK]
                add(''.join(f'<vertex x="{a:.17g}" y="{b:.17g}" z="{c:.17g}"/>\n' for a, b, c in points))
            add('</vertices><triangles>\n')
            for begin in range(0, geometry.triangle_count, _CHUNK):
                faces = geometry.faces[begin:begin + _CHUNK]
                if color_id is None:
                    add(''.join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>\n' for a, b, c in faces))
                else:
                    labels = mesh.group_labels[begin:begin + _CHUNK]
                    add(''.join(f'<triangle v1="{a}" v2="{b}" v3="{c}" pid="{color_id}" p1="{slot}"/>\n'
                                for (a, b, c), slot in zip(faces, labels, strict=True)))
            add('</triangles></mesh></object>\n')
        add('</resources><build>\n')
        for identity in ids.values():
            # No bed re-centering, machine configuration, or scale transform.
            add(f'<item objectid="{identity}"/>\n')
        add('</build></model>\n')


def _write_package(target, prepared, title):
    with ZipFile(target, 'x', compression=ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', f'<?xml version="1.0" encoding="UTF-8"?>\n'
                         f'<Types xmlns="{CONTENT_TYPES}">'
                         '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                         '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
                         '</Types>')
        archive.writestr('_rels/.rels', f'<?xml version="1.0" encoding="UTF-8"?>\n'
                         f'<Relationships xmlns="{RELATIONS}"><Relationship Id="rel0" Target="/{MODEL_PART}" '
                         'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        _write_model(archive, prepared, title)


def save_native_3mf(path, prepared, *, before_replace=None):
    """Stage a bounded model-only package and replace only after a recheck."""
    if (not isinstance(prepared, Native3MF) or not prepared.objects
            or sum(mesh.geometry.triangle_count for mesh in prepared.objects) != prepared.triangle_count
            or sum(mesh.group_count for mesh in prepared.objects) != prepared.painted_groups):
        raise ValueError('Review the current mesh export settings again.')
    target = Path(path).absolute()
    if target.suffix.casefold() != '.3mf':
        target = target.with_suffix('.3mf')
    title = ''.join(value for value in target.stem if value.isprintable())[:120] or 'FluentCAD'
    with TemporaryDirectory(prefix='.fluentcad-3mf-', dir=target.parent) as directory:
        staged = Path(directory) / 'meshes.3mf'
        _write_package(staged, prepared, title)
        if before_replace is not None:
            before_replace()
        staged.replace(target)
    return target

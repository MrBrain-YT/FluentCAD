"""Native VTK PBR finish without changing canonical triangle or picking IDs."""
import numpy as np
import pyvista as pv

from UI.model.appearance_finish import DEFAULT_FINISH, finish_key
from UI.model.viewport_actor_mirror import same_vtk_texture


ORM_TEXTURE = 'materialTex'
ALBEDO_TEXTURE = 'albedoTex'


def face_finish_keys(owners, body_finishes, face_styles):
    """Resolve per-face finish; a direct face color without a finish uses defaults."""
    result = {}
    for index, owner in enumerate(owners):
        style = face_styles.get(index, {})
        if 'color' in style or 'finish' in style:
            finish = finish_key(style.get('finish'))
        else:
            finish = finish_key(body_finishes.get(owner))
        if finish != DEFAULT_FINISH:
            result[index] = finish
    return result


def build_finish_layer(mesh, by_face):
    """Return a presentation mesh and ORM texture; input arrays stay unmodified.

    At a boundary two triangles may share a canonical vertex yet need different
    UVs. Preserve canonical connectivity where possible and only add the copies
    required by those conflicting assignments. Cell arrays are shared unchanged.
    """
    if not by_face or not mesh.n_cells:
        return mesh, None
    if not isinstance(mesh, pv.PolyData) or not mesh.is_all_triangles:
        return mesh, None

    face_ids = np.asarray(mesh.cell_data['face_id'])
    # An atlas index, rather than a tuple of material values, is all the
    # geometry layer needs. Face IDs need not be consecutive on hidden meshes.
    finishes = [DEFAULT_FINISH, *sorted(set(by_face.values()) - {DEFAULT_FINISH})]
    index_for_key = {key: index for index, key in enumerate(finishes)}
    atlas_face_ids = np.array(sorted(by_face), dtype=face_ids.dtype)
    atlas_face_styles = np.array([index_for_key[by_face[face]] for face in atlas_face_ids], dtype=np.intp)
    if len(finishes) == 1:
        return mesh, None
    nearest = np.searchsorted(atlas_face_ids, face_ids)
    nearest = np.minimum(nearest, len(atlas_face_ids) - 1)
    indices = np.where(atlas_face_ids[nearest] == face_ids, atlas_face_styles[nearest], 0)
    if not np.any(indices):
        return mesh, None

    faces = mesh.faces.reshape((-1, 4))
    points = faces[:, 1:].ravel().astype(np.intp, copy=False)
    style_count = len(finishes)
    # Unique packed pairs sort by point and then by style, allowing each
    # point's first pair to reuse its original index.
    pair_keys, inverse = np.unique(points * style_count + np.repeat(indices, 3), return_inverse=True)
    ids, style_ids = divmod(pair_keys, style_count)
    _, first = np.unique(ids, return_index=True)
    extra = np.ones(len(pair_keys), dtype=bool)
    extra[first] = False
    remapped = ids.copy()
    remapped[extra] = mesh.n_points + np.arange(np.count_nonzero(extra))
    # Both dimensions remain small even if a project accumulates thousands
    # of detached finishes, since there are only 101 x 101 possible pairs.
    width = min(style_count, 128)
    height = (style_count + width - 1) // width
    uv = np.empty((mesh.n_points + np.count_nonzero(extra), 2), dtype=np.float32)
    uv[:] = (.5 / width, .5 / height)
    rows, columns = divmod(style_ids, width)
    uv[remapped, 0] = (columns + .5) / width
    uv[remapped, 1] = (rows + .5) / height
    if np.any(extra):
        subset = np.concatenate((np.arange(mesh.n_points), ids[extra]))
        rewritten = faces.copy()
        rewritten[:, 1:] = remapped[inverse].reshape((-1, 3))
        decorated = pv.PolyData(np.asarray(mesh.points)[subset], faces=rewritten.ravel())
        decorated.GetCellData().ShallowCopy(mesh.GetCellData())
        decorated.GetFieldData().ShallowCopy(mesh.GetFieldData())
        for name, values in mesh.point_data.items():
            decorated.point_data[name] = np.asarray(values)[subset]
        if mesh.point_data.active_normals_name:
            decorated.point_data.active_normals_name = mesh.point_data.active_normals_name
    else:
        decorated = mesh.copy(deep=False)
    decorated.active_texture_coordinates = uv

    # ORM is linear RGB: occlusion is neutral, and the other two channels
    # encode independently varying roughness and metalness.
    pixels = np.zeros((height * width, 3), dtype=np.uint8)
    percent = np.asarray(finishes, dtype=np.uint16)
    pixels[:style_count, 0] = 255
    pixels[:style_count, 1:] = (percent * 255 + 50) // 100
    # PyVista interprets a NumPy image from top to bottom; VTK UVs start
    # at the bottom, so send the rows in reverse order.
    texture = pv.numpy_to_texture(pixels.reshape((height, width, 3))[::-1].copy())
    texture.InterpolateOff()
    texture.RepeatOff()
    texture.EdgeClampOn()
    return decorated, texture


def set_finish_texture(actor, texture, *, enabled, albedo=None):
    prop = actor.GetProperty()
    active = texture is not None and enabled
    for name, requested, attach in ((ORM_TEXTURE, texture, prop.SetORMTexture),
                                    (ALBEDO_TEXTURE, albedo, prop.SetBaseColorTexture)):
        want = requested if active else None
        current = prop.GetTexture(name)
        same_texture = same_vtk_texture(current, want)
        if current is not None and not same_texture:
            prop.RemoveTexture(name)
        if want is not None and not same_texture:
            attach(want)
    roughness, metalness = (100, 100) if active else DEFAULT_FINISH
    prop.SetRoughness(roughness / 100)
    prop.SetMetallic(metalness / 100)

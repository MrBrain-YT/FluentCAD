"""Identity-stable reversible mesh organization operations."""
from dataclasses import replace
from uuid import uuid4

from UI.model.document_mesh import MAX_MESHES, mesh_document


def selected_meshes(meshes, identities):
    sequence = mesh_document(meshes)
    if not isinstance(identities, (tuple, list, set, frozenset)) or not identities:
        raise ValueError('Select at least one mesh body.')
    if any(not isinstance(value, str) or not value for value in identities):
        raise ValueError('Invalid mesh selection.')
    identities = frozenset(identities)
    matches = tuple(mesh for mesh in sequence if mesh.identity in identities)
    if len(matches) != len(identities):
        raise ValueError('One of the selected mesh bodies no longer exists.')
    return sequence, matches


def rename_mesh(meshes, identity, name):
    sequence, (selected,) = selected_meshes(meshes, (identity,))
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120 or not name.strip().isprintable():
        raise ValueError('Enter a printable mesh name of up to 120 characters.')
    name = name.strip()
    if name == selected.name:
        return sequence
    if any(mesh is not selected and mesh.name.casefold() == name.casefold() for mesh in sequence):
        raise ValueError('A mesh with that name already exists.')
    return mesh_document(replace(mesh, name=name) if mesh is selected else mesh for mesh in sequence)


def remove_meshes(meshes, identities):
    sequence, selected = selected_meshes(meshes, identities)
    keys = {mesh.identity for mesh in selected}
    return mesh_document(mesh for mesh in sequence if mesh.identity not in keys)


def duplicate_meshes(meshes, identities, suffix='Copy'):
    sequence, selected = selected_meshes(meshes, identities)
    if len(sequence) + len(selected) > MAX_MESHES:
        # Keep the more expensive byte-budget validation as the final gate.
        raise ValueError('Duplicating these meshes would exceed the document mesh limit.')
    if not isinstance(suffix, str) or not suffix.isprintable() or not 1 <= len(suffix) <= 64:
        raise ValueError('Invalid mesh copy label.')
    known = {mesh.name.casefold() for mesh in sequence}
    copies = []
    for mesh in selected:
        index = 1
        while True:
            ending = ' · ' + suffix + (f' {index}' if index > 1 else '')
            candidate = mesh.name[:120 - len(ending)].rstrip() + ending
            if candidate.casefold() not in known:
                known.add(candidate.casefold())
                break
            index += 1
        copies.append(replace(mesh, identity=uuid4().hex, name=candidate))
    return mesh_document((*sequence, *copies))

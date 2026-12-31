"""Separate complete threads from unrelated picks before closing any mouths."""
from build123d import GeomType

from UI.model.remove_modeled_thread import interrupted_helix, thread_targets, try_remove_thread
from UI.model.split_face_review import same_patch_locus


def picked_threads(shape, faces, indices):
    """Return all touched thread groups, also in a mixed Ctrl selection."""
    if not any(f.geom_type == GeomType.BSPLINE for f in faces):
        return ()
    ids = thread_targets(None, shape, indices)
    if ids or len(indices) == 1:
        return ids
    result = set()
    for i in indices:
        if i not in result and (faces[i].geom_type == GeomType.BSPLINE
                                or any(e.geom_type == GeomType.BSPLINE for e in faces[i].edges())):
            result.update(thread_targets(None, shape, (i,)))
    return tuple(sorted(result))


def restore_threads(body, selected, *, mixed_only=False):
    """Restore smooth carriers first. Pin other picks to unchanged patches.

    Plugging every inner wire of a mixed selection could fill a threaded
    through-hole along with an independent hole that really should be filled.
    """
    faces = tuple(body.faces())
    picked = set(selected)
    ids = tuple(i for i, face in enumerate(faces) if face in picked)
    targets = picked_threads(body, faces, ids)
    if not targets:
        if not mixed_only and interrupted_helix(faces, selected):
            raise ValueError('The selected helical cut has no verified replacement wall.')
        return None
    if mixed_only and targets == ids:
        return None
    if not set(targets) <= set(ids):
        raise ValueError('Select the complete thread to restore its smooth wall.')
    thread = tuple(faces[i] for i in targets)
    smooth = try_remove_thread(body, thread)
    if smooth is None:
        raise ValueError('Could not restore the threaded wall.')
    remaining = picked.difference(thread)
    if not remaining:
        return smooth, (), thread
    current = tuple(smooth.faces())
    matched = set()
    for old in remaining:
        hits = [i for i, f in enumerate(current) if same_patch_locus(old, f)]
        if len(hits) != 1 or hits[0] in matched:
            raise ValueError('Another selected face intersects the thread.')
        matched.add(hits[0])
    return smooth, tuple(sorted(matched)), thread

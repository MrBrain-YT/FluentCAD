"""Remove selected native solid faces and heal their remaining supports."""
from math import isfinite

import build123d as cad
from OCP.BOPAlgo import BOPAlgo_RemoveFeatures
from OCP.Standard import Standard_Failure

DELETE_FACE_HEAL_KIND = 'delete_face_heal'
MAX_HEAL_FACES = 96


def _heal_one(stock, selected):
    if len(selected) >= len(stock.faces()):
        raise ValueError('Leave at least one support face to heal the body.')
    builder = BOPAlgo_RemoveFeatures()
    builder.SetShape(stock.wrapped)
    builder.SetToFillHistory(True)
    for face in selected:
        builder.AddFaceToRemove(face.wrapped)
    try:
        builder.Perform()
        if builder.HasErrors() or builder.HasWarnings() or builder.Shape().IsNull():
            raise ValueError('The selected faces could not all be removed and healed.')
        pieces = tuple(cad.Compound(builder.Shape()).solids())
        if len(pieces) != 1 or not all(builder.IsDeleted(face.wrapped) for face in selected):
            raise ValueError('The selected faces could not all be removed and healed.')
        healed, = pieces
        if not healed.is_valid or not isfinite(healed.volume) or healed.volume <= 1e-8 or healed.is_same(stock):
            raise ValueError('Face healing did not produce one valid closed solid.')
        # Do not silently return a selected face witness that is still in the body.
        if any(face.is_same(old) for face in healed.faces() for old in selected):
            raise ValueError('At least one selected face remained after healing.')
        return healed
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('The selected faces could not all be removed and healed.') from exc


def delete_face_heal(shape, indices):
    """Heal all reviewed faces in one transaction without touching other stock."""
    if shape is None or not hasattr(shape, 'solids') or not shape.is_valid:
        raise ValueError('Choose a valid solid body before healing faces.')
    indices = tuple(indices)
    faces, bodies = list(shape.faces()), list(shape.solids())
    if (not 1 <= len(indices) <= MAX_HEAL_FACES or any(type(i) is not int or not 0 <= i < len(faces) for i in indices)
            or len(set(indices)) != len(indices)):
        raise ValueError(f'Select one to {MAX_HEAL_FACES} distinct solid faces to remove.')
    selected = [faces[i] for i in indices]
    wanted = {hash(face.wrapped): [] for face in selected}
    for face in selected:
        wanted[hash(face.wrapped)].append(face)
    jobs = [[] for _ in bodies]
    mapped = []
    for i, body in enumerate(bodies):
        for face in body.faces():
            if any(face.is_same(candidate) for candidate in wanted.get(hash(face.wrapped), ())):
                jobs[i].append(face)
                mapped.append(face)
    if any(sum(face.is_same(candidate) for candidate in mapped) != 1 for face in selected):
        raise ValueError('Every selected face must belong to exactly one solid body.')
    output = [_heal_one(body, group) if group else body for body, group in zip(bodies, jobs, strict=True)]
    healed = cad.Part(output)
    if not healed.is_valid or len(healed.solids()) != len(bodies):
        raise ValueError('Healing did not preserve the original solid count.')
    return healed

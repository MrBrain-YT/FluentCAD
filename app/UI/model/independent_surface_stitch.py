"""Separate exact closed solids with one stable source anchor per shell."""

from dataclasses import dataclass
from itertools import combinations
import math

import build123d as cad
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_OUT

from UI.model.cavity_surface_stitch import (
    _boundary_point,_classify,_individual_solid,_sew_verified_shell_collection,
)
from UI.model.manifold_surface_stitch import _verify_face_map

INDEPENDENT_STITCH_MODE = 'native_independent_shells'
INDEPENDENT_STITCH_ARCHIVE = 497
_MAX_INDEPENDENT_SHELLS = 6
_MIN_CLEARANCE = 2.e-5


@dataclass(frozen=True)
class IndependentStitch:
    shape: cad.Part
    anchors: tuple


def _require_disjoint_material(solids):
    for first,second in combinations(solids,2):
        gap=first.shells()[0].distance_to(second.shells()[0])
        if not math.isfinite(gap) or gap<=_MIN_CLEARANCE:
            raise ValueError('Independent Stitch shells touch, intersect or have insufficient clearance.')
        if (_classify(first,_boundary_point(second))!=TopAbs_OUT
                or _classify(second,_boundary_point(first))!=TopAbs_OUT):
            raise ValueError('Independent Stitch will not turn an enclosed cavity into a filled body.')


def _ordered_source_components(solids,counts,face_map,source_ids):
    owners=tuple(index for index,solid in enumerate(solids) for _ in solid.faces())
    cursor=0
    anchors={}
    for identity,count in zip(source_ids,counts,strict=True):
        mapped={owners[position] for position in face_map[cursor:cursor+count]}
        cursor+=count
        if len(mapped)!=1:
            raise ValueError('A selected source surface belongs to more than one sewn shell.')
        shell,=mapped
        anchors.setdefault(shell,identity)
    if len(anchors)!=len(solids):
        raise ValueError('Could not establish a stable source identity for every independent shell.')
    # Source order, not physical position or kernel compound order, determines
    # result order and the stable feature body IDs.
    return tuple((solids[index],identity) for index,identity in anchors.items())


def stitch_independent_shells(surfaces,source_ids):
    surfaces,source_ids=tuple(surfaces),tuple(source_ids)
    if (len(surfaces)!=len(source_ids) or any(not isinstance(identity,str) or not identity for identity in source_ids)
            or len(set(source_ids))!=len(source_ids)):
        raise ValueError('Choose distinct named sources for Independent Stitch.')
    try:
        sewing,copied,native,counts=_sew_verified_shell_collection(surfaces)
        if not 2<=len(native)<=_MAX_INDEPENDENT_SHELLS:
            raise ValueError('Independent Stitch requires two to six complete closed shells.')
        solids=tuple(_individual_solid(shell) for shell in native)
        _require_disjoint_material(solids)
        outputs=tuple(face for solid in solids for face in solid.faces())
        face_map=_verify_face_map(sewing,copied,outputs)
        ordered=_ordered_source_components(solids,counts,face_map,source_ids)
        shape=cad.Part([solid for solid,_ in ordered])
        if not shape.is_valid or len(shape.solids())!=len(ordered):
            raise ValueError('Could not create separate exact solids from the verified shells.')
        return IndependentStitch(shape,tuple(identity for _,identity in ordered))
    except Standard_Failure as error:
        raise ValueError('Could not create separate exact solids from the verified shells.') from error

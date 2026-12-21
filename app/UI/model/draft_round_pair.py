"""Simultaneous independent Draft for concentric inner and outer round walls."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common,BRepAlgoAPI_Cut,BRepAlgoAPI_Fuse
from OCP.Standard import Standard_Failure

from UI.model.prismatic_face_offset import _solid_boolean
from UI.model.round_draft import (
    DraftBand, MIN_RADIUS, ROUND_DRAFT_FACES, TOL, _bands, _primitive, _round_wall,_verify,_volume,
)

ROUND_PAIR_ANGLES = 'draft_round_pair_angles'
ROUND_PAIR_ANGLES_VERSION = 301


@dataclass(frozen=True)
class RoundBandPair:
    inner: DraftBand
    outer: DraftBand

    def stock(self,support,axis,x_dir,*,original=False):
        a,b = self.inner,self.outer
        if abs(a.low-b.low)>TOL or abs(a.high-b.high)>TOL:
            raise ValueError('The inner and outer Draft bands must span the same axial interval.')
        frame = cad.Plane(support.axis_center+axis*a.low,x_dir=x_dir,z_dir=axis)
        ra,rb = (a.original,b.original) if original else (a.desired,b.desired)
        if min(ra)<=MIN_RADIUS or min(rb[i]-ra[i] for i in range(2))<=TOL:
            raise ValueError('The two round Draft walls intersect or leave zero wall thickness.')
        height = a.high-a.low
        inner,outer = (_primitive(frame,radii,height) for radii in (ra,rb))
        stock = _solid_boolean(BRepAlgoAPI_Cut,outer,inner,positive=True)
        measured = _volume(rb,height)-_volume(ra,height)
        if not math.isclose(stock.volume,measured,rel_tol=5.e-8,abs_tol=1.e-7):
            raise ValueError('Could not construct an exact concentric Draft band.')
        return stock


def _pair(body,datum,direction):
    caps = [face for face in body.faces() if face.geom_type==cad.GeomType.PLANE]
    actual = [face for face in body.faces() if face.geom_type in ROUND_DRAFT_FACES]
    if (len(body.faces())!=4 or len(caps)!=2 or len(actual)!=2 or len(body.shells())!=1
            or any(len(face.inner_wires())!=1 or abs(face.normal_at().dot(direction))<1.-1.e-9 for face in caps)):
        raise ValueError('Independent Round Draft needs a complete concentric tube with two flat annular ends.')
    reviewed = {face:_round_wall(face,datum,direction,body=body) for face in actual}
    paired = sorted(reviewed.values(),key=lambda entry:entry.material)
    inner,outer = paired
    if (inner.material!=-1 or outer.material!=1 or (inner.axis_center-outer.axis_center).length>TOL
            or abs(inner.low-outer.low)>TOL or abs(inner.high-outer.high)>TOL
            or min(outer.first-inner.first,outer.last-inner.last)<=TOL):
        raise ValueError('Independent Round Draft needs two coaxial walls spanning the same complete annular ends.')
    return reviewed,inner,outer


def _continuous(original,bands):
    return [DraftBand(band.low,band.high,(original.radius(band.low),original.radius(band.high)),
                      (original.radius(band.low),original.radius(band.high))) for band in bands]


def _changed(bands):
    return any(any(abs(a-b)>1.e-8 for a,b in zip(band.original,band.desired,strict=True)) for band in bands)


def draft_round_pair(body,selected,datum,sides,angle_mode,flip,mode):
    """Build the final annular volume directly, never transiently crossing old walls."""
    direction = -datum.z_dir if flip else datum.z_dir
    try:
        by_face,inner,outer = _pair(body,datum,direction)
        if not selected or any(face not in by_face for face,_ in selected):
            raise ValueError('Select the complete inner or outer Draft wall, not an end cap.')
        options = {}
        for face,angles in selected:
            wall = by_face[face]
            if wall.material in options:
                raise ValueError('Each complete round Draft wall needs one distinct setting.')
            options[wall.material] = _bands(wall,angles.first,angles.second,sides,angle_mode,mode)
        fallback = next(iter(options.values()))
        inner_bands = options.get(-1) or _continuous(inner,fallback)
        outer_bands = options.get(1) or _continuous(outer,fallback)
        baseline_pair = RoundBandPair(DraftBand(inner.low,inner.high,(inner.first,inner.last),(inner.first,inner.last)),
                                      DraftBand(outer.low,outer.high,(outer.first,outer.last),(outer.first,outer.last)))
        baseline = baseline_pair.stock(outer,direction,datum.x_dir,original=True)
        overlap = _solid_boolean(BRepAlgoAPI_Common,body,baseline)
        if (not math.isclose(overlap.volume,body.volume,rel_tol=5.e-8,abs_tol=1.e-7)
                or not math.isclose(baseline.volume,body.volume,rel_tol=5.e-8,abs_tol=1.e-7)):
            raise ValueError('Cannot certify the original annular Draft stock.')
        changed = tuple(face for face,_ in selected if _changed(options[by_face[face].material]))
        if not changed:
            return body,()
        pairs = [RoundBandPair(a,b) for a,b in zip(inner_bands,outer_bands,strict=True)]
        reviewed = [piece.stock(outer,direction,datum.x_dir) for piece in pairs]
        combined = reviewed[0]
        if len(reviewed)>1:
            for piece in reviewed[1:]:
                combined = _solid_boolean(BRepAlgoAPI_Fuse,combined,piece,positive=True)
        if (not math.isclose(combined.volume,sum(piece.volume for piece in reviewed),rel_tol=5.e-8,abs_tol=1.e-7)
                or len(combined.shells())!=1):
            raise ValueError('Independent round bands did not preserve the reviewed neutral annulus.')
        _verify(combined,datum,direction,inner,inner_bands)
        _verify(combined,datum,direction,outer,outer_bands)
        rs = [f for f in combined.faces() if f.geom_type==cad.GeomType.PLANE]
        if len(rs)!=2 or any(len(cap.inner_wires())!=1 for cap in rs):
            raise ValueError('A reviewed round Draft end lost its through opening.')
        return combined,changed
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('OpenCascade could not rebuild the independent concentric Draft walls.') from exc

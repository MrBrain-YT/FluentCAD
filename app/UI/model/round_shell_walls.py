"""Independent normal wall offsets for full cylinders and conical frustums."""
from dataclasses import dataclass, replace
import math

import build123d as cad
from OCP.BOPAlgo import BOPAlgo_Operation
from OCP.Standard import Standard_Failure

from UI.model.convex_shell_walls import _boolean, _offset_pair, _same_volume, _volume
from UI.model.prismatic_face_offset import _area_and_topology
from UI.model.round_surface_support import RoundSupport, band_face, round_band, support_of

ROUND_SHELL_WALLS = 'round_shell_walls'
ROUND_SHELL_WALLS_VERSION = 300
_KINDS = (cad.GeomType.CYLINDER,cad.GeomType.CONE)


@dataclass(frozen=True)
class RoundStock:
    support: RoundSupport
    side: cad.Face
    bottom: cad.Face
    top: cad.Face
    tolerance: float

    @property
    def faces(self):
        return self.bottom,self.side,self.top


def _find_cap(body,side,support,station,outward,tolerance):
    matching = [face for face in body.faces()
                if face.geom_type==cad.GeomType.PLANE and not face.inner_wires()
                and face.normal_at().dot(support.axis)*outward>1.-1.e-9
                and abs(support.station(face.center())-station)<=tolerance]
    if len(matching)!=1:
        raise ValueError('Round Shell needs two distinct complete planar disk ends.')
    face, = matching
    edges = tuple(face.edges())
    if (len(edges)!=1 or edges[0].geom_type!=cad.GeomType.CIRCLE or not edges[0].is_closed
            or not any(edges[0].is_same(edge) for edge in side.edges())
            or (edges[0].arc_center-support.point(station)).length>tolerance
            or abs(edges[0].radius-support.radius(station))>tolerance
            or not math.isclose(face.area,math.pi*support.radius(station)**2,rel_tol=5.e-8)):
        raise ValueError('Round Shell needs two full coaxial disk ends without existing openings.')
    return face


def round_stock(body):
    if not isinstance(body,cad.Solid) or not body.is_valid or len(body.shells())!=1 or len(body.faces())!=3:
        raise ValueError('Independent Round Shell walls require one capped cylinder or conical frustum.')
    curved = [face for face in body.faces() if face.geom_type in _KINDS]
    if len(curved)!=1:
        raise ValueError('Choose a full cylinder or conical frustum with two flat disk caps.')
    side, = curved
    support = support_of(side)
    if not support.full_wrap(side):
        raise ValueError('Round Shell needs one complete native round wall without radial cuts.')
    epsilon = support.tolerance
    if min(support.radius(support.start),support.radius(support.end))<=epsilon:
        raise ValueError('A Round Shell end cannot meet the apex or rotation axis.')
    bottom = _find_cap(body,side,support,support.start,-1,epsilon)
    top = _find_cap(body,side,support,support.end,1,epsilon)
    point = side.position_at(.43,.47)
    radial = point-support.point(support.station(point))
    if side.normal_at(point).dot(radial)<=epsilon:
        raise ValueError('Round Shell requires an exterior round wall, not a hollow radial support.')
    return RoundStock(support,side,bottom,top,epsilon)


def _frustum_volume(support,low,high):
    a,b = support.radius(low),support.radius(high)
    return math.pi*(high-low)*(a*a+a*b+b*b)/3.


def _band(support,low,high,tolerance):
    if high-low<=tolerance or min(support.radius(low),support.radius(high))<=tolerance:
        raise ValueError('The selected thicknesses collapse the round cavity or meet the cone apex.')
    shape = round_band(support,low,high)
    if not shape.is_valid or not _same_volume(shape.volume,_frustum_volume(support,low,high),tolerance):
        raise ValueError('Could not construct an exact round Shell interval.')
    return shape


def _independent_pairs(stock,openings,walls,default):
    selected, overrides = set(),{}
    for original in openings:
        candidates = [i for i,f in enumerate(stock.faces) if f.is_same(original)]
        if len(candidates)!=1 or candidates[0]==1 or candidates[0] in selected:
            raise ValueError('Use one or both round end caps as the openings, not the lateral wall.')
        selected.add(candidates[0])
    for original,inside,outside in walls:
        candidates = [i for i,f in enumerate(stock.faces) if f.is_same(original)]
        if len(candidates)!=1 or candidates[0] in overrides or candidates[0] in selected:
            raise ValueError('Choose distinct retained Round Shell walls, not an opening.')
        overrides[candidates[0]] = _offset_pair(inside,outside)
    if not overrides:
        raise ValueError('Choose at least one retained Round Shell wall.')
    pairs = [overrides.get(i,default) if i not in selected else (0.,0.) for i in range(3)]
    return selected,pairs


def _check_end(shape,stock,station,opening,tolerance):
    native = stock.support
    ends = [face for face in shape.faces()
            if face.geom_type==cad.GeomType.PLANE and abs(native.station(face.center())-station)<=tolerance
            and abs(face.normal_at().dot(native.axis))>1.-1.e-9]
    if len(ends)!=1 or len(ends[0].inner_wires())!=int(opening):
        raise ValueError('A round end did not retain its requested cap or annular rim.')


def independent_round_shell(body,openings,thickness,outside,walls):
    try:
        stock = round_stock(body)
        support,tol = stock.support,stock.tolerance
        if not math.isfinite(thickness) or not thickness or thickness>0. and outside!=0.:
            raise ValueError('Enter valid default inside or outside Round Shell thicknesses.')
        default = _offset_pair(max(0.,-thickness),thickness if thickness>0. else outside)
        selected,(bottom,wall,top) = _independent_pairs(stock,openings,walls,default)
        low,high = support.start,support.end
        factor = math.hypot(1.,support.slope)
        exterior = replace(support,base_radius=support.base_radius+wall[1]*factor)
        interior = replace(support,base_radius=support.base_radius-wall[0]*factor)
        a,b = low-bottom[1],high+top[1]
        c,d = low+bottom[0],high-top[0]
        if (not _same_volume(body.volume,_frustum_volume(support,low,high),tol)
                or min(exterior.radius(z)-interior.radius(z) for z in (c,d))<=tol):
            raise ValueError('Could not certify the baseline solid or a positive normal wall thickness.')
        outside_body = _band(exterior,a,b,tol) if any(pair[1] for pair in (bottom,wall,top)) else body
        cavity = _band(interior,c,d,tol)
        expected_loss = cavity.volume
        if selected:
            overrun = max(50.*tol,1.e-5)
            cutter = _band(interior,c-overrun*(0 in selected),d+overrun*(2 in selected),tol)
        else:
            cutter = cavity
        common = _boolean(outside_body,cutter,BOPAlgo_Operation.BOPAlgo_COMMON)
        if not _same_volume(_volume(common),expected_loss,tol):
            raise ValueError('The round cavity would remove material beyond the reviewed openings.')
        result = _boolean(outside_body,cutter,BOPAlgo_Operation.BOPAlgo_CUT)
        solids = tuple(result.solids())
        if (len(solids)!=1 or not solids[0].is_valid or len(solids[0].shells())!=(1 if selected else 2)
                or not _same_volume(solids[0].volume,outside_body.volume-expected_loss,tol)):
            raise ValueError('Could not retain one exact round shell at the requested thicknesses.')
        shell, = solids
        _check_end(shell,stock,a,0 in selected,tol)
        _check_end(shell,stock,b,2 in selected,tol)
        for expected in (band_face(outside_body,support.kind),band_face(cavity,support.kind)):
            matches = [f for f in shell.faces() if f.geom_type==support.kind and _area_and_topology(expected,f,tol)]
            if len(matches)!=1:
                raise ValueError('The inner or outer native round wall does not match the reviewed offset.')
        return shell
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('OpenCascade could not build the independent Round Shell walls.') from exc

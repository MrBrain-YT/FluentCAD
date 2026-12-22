"""One exact four-sided tray with individually relieved corners and developed bends."""
from dataclasses import dataclass
import math

import build123d as cad

from UI.model.sheet_base_flange import flange_parameters
from UI.model.sheet_corner_relief import _check_cutout_clearance
from UI.model.sheet_edge_flange import bend_return_solid,existing_base_cutouts,_rectangular_local_bounds
from UI.model.surface_body import patch_planar_profile
from UI.model.transforms import apply_to_body

PERIMETER_RELIEF='perimeter_reliefs'
PERIMETER_RELIEF_ARCHIVE=350
# Ordered counterclockwise, each side starts at the preceding corner.
CORNERS=('x-min/y-min','x-max/y-min','x-max/y-max','x-min/y-max')
SIDES=('y-min','x-max','y-max','x-min')
SIGNS=((-1.,-1.),(1.,-1.),(1.,1.),(-1.,1.))


def _dimension(value):
    return ((type(value) in (float,int) and math.isfinite(value)) or
            (type(value) is str and bool(value.strip()) and len(value)<=256))


def perimeter_relief_parameters(corners,bends,*,base_cutouts=False):
    if (not isinstance(corners,dict) or set(corners)!=set(CORNERS) or
            not isinstance(bends,dict) or set(bends)!=set(SIDES) or type(base_cutouts) is not bool):
        raise ValueError('Specify all four corner reliefs and four perimeter bends.')
    for corner,settings in corners.items():
        if (not isinstance(settings,dict) or set(settings)!={'shape','x','y'} or
                settings['shape'] not in ('rectangle','triangle','round') or
                not all(_dimension(settings[k]) for k in ('x','y'))):
            raise ValueError('Choose a shape and two valid setbacks for each perimeter corner.')
    for side,settings in bends.items():
        if (not isinstance(settings,dict) or set(settings)!={'radius','angle','length','direction'} or
                settings['direction'] not in ('positive','negative') or
                not all(_dimension(settings[k]) for k in ('radius','angle','length'))):
            raise ValueError('Specify the radius, angle, leg and direction for each perimeter bend.')
    return {PERIMETER_RELIEF:{'corners':{k:dict(corners[k]) for k in CORNERS},
                              'bends':{k:dict(bends[k]) for k in SIDES}},
            **({'base_cutouts':True} if base_cutouts else {})}


@dataclass(frozen=True)
class PerimeterCorner:
    name: str
    point: tuple
    signs: tuple
    x: float
    y: float
    profile: str

    @property
    def area(self):
        return self.x*self.y*({'triangle':.5,'round':math.pi/4.,'rectangle':1.}[self.profile])

    @property
    def bounds(self):
        a,b=self.point
        sx,sy=self.signs
        x=sorted((a,a-sx*self.x))
        y=sorted((b,b-sy*self.y))
        return (*x,*y)


@dataclass(frozen=True)
class PerimeterBend:
    name: str
    corner: int
    start: float
    width: float
    radius: float
    angle: float
    length: float
    sign: float


@dataclass(frozen=True)
class PerimeterLayout:
    stock: tuple
    origin: tuple
    low: float
    thickness: float
    corners: tuple[PerimeterCorner,...]
    bends: tuple[PerimeterBend,...]
    holes: tuple
    rectangles: tuple

    @property
    def forming_bends(self):
        return tuple((bend.radius,bend.angle,bend.sign) for bend in self.bends)


def perimeter_layout(sketch,base_args,args,number,base_number):
    if (not isinstance(args,dict) or set(args)-{'base_cutouts'}!={PERIMETER_RELIEF}
            or ('base_cutouts' in args and args['base_cutouts'] is not True)
            or not isinstance(settings:=args[PERIMETER_RELIEF],dict) or set(settings)!={'corners','bends'}):
        raise ValueError('Invalid perimeter relief settings.')
    settings=perimeter_relief_parameters(**settings,base_cutouts=args.get('base_cutouts',False))[PERIMETER_RELIEF]
    rule=flange_parameters(base_args['profile_key'],base_args['base_id'],base_args['rule'],base_args['orientation'])
    t=base_number(rule['rule']['thickness'])
    profile=patch_planar_profile(sketch,{'profile_key':rule['profile_key']}).face
    bounds=_rectangular_local_bounds(sketch,profile,allow_cutouts=args.get('base_cutouts',False))
    x0,x1,y0,y1=bounds
    x,y=x1-x0,y1-y0
    holes,rectangles,polygons=existing_base_cutouts(sketch,profile,bounds,'x-max')
    if not 1.e-5<=t<=1.e5:
        raise ValueError('Valid positive sheet thickness is required.')
    corners=[]
    for name,position,signs in zip(CORNERS,((0.,0.),(x,0.),(x,y),(0.,y)),SIGNS,strict=True):
        data=settings['corners'][name]
        sx,sy=number(data['x']),number(data['y'])
        mode=data['shape']
        if not (1.e-4<=sx<x-1.e-4 and 1.e-4<=sy<y-1.e-4):
            raise ValueError('Corner setbacks must leave material on both adjacent edges.')
        if mode=='round' and not math.isclose(sx,sy,rel_tol=0.,abs_tol=1.e-9):
            raise ValueError('Round perimeter reliefs need equal X and Y setbacks.')
        if mode=='round':sy=sx
        corner=PerimeterCorner(name,position,signs,sx,sy,mode)
        _check_cutout_clearance(position,signs,sx,sy,mode,holes,polygons)
        corners.append(corner)
    # Conservatively certify the four relief footprints are separated even
    # when diagonally opposite large triangular or circular notches occur.
    for i,first in enumerate(corners):
        a,b,c,d=first.bounds
        for second in corners[i+1:]:
            e,f,g,h=second.bounds
            if min(b,f)-max(a,e)>=-1.e-6 and min(d,h)-max(c,g)>=-1.e-6:
                raise ValueError('Perimeter corner relief footprints overlap or touch.')
    bends=[]
    for i,name in enumerate(SIDES):
        a,b=corners[i],corners[(i+1)%4]
        axis='x' if i%2==0 else 'y'
        start,end=getattr(a,axis),getattr(b,axis)
        span=(x if axis=='x' else y)-start-end
        data=settings['bends'][name]
        radius,angle,leg=(number(data[k]) for k in ('radius','angle','length'))
        if not (span>1.e-4 and 1.e-5<=radius<=1.e5 and 1.<=angle<=90. and 1.e-5<=leg<=1.e5):
            raise ValueError('Use positive perimeter bends, angles from 1 to 90°, and separated roots.')
        bends.append(PerimeterBend(name,i,start,span,radius,angle,leg,
                                   1. if data['direction']=='positive' else -1.))
    low={'normal':0.,'reverse':-t,'center':-.5*t}[rule['orientation']]
    return PerimeterLayout((x,y),(x0,y0),low,t,tuple(corners),tuple(bends),tuple(holes),tuple(rectangles))


def _cutter(frame,layout,corner):
    t=layout.thickness
    over=max(1.e-5,t*1.e-4)
    x,y=(a+b for a,b in zip(layout.origin,corner.point,strict=True))
    z=layout.low-over
    sx,sy=corner.signs
    if corner.profile=='round':
        return cad.Solid.make_cylinder(corner.x,t+2.*over,
                                      cad.Plane(frame.from_local_coords((x,y,z)),z_dir=frame.z_dir))
    a,b=corner.x,corner.y
    local=((-a,-b),(over,-b),(over,over),(-a,over)) if corner.profile=='rectangle' else (
                    (over,-b*(1.+over/a)),(over,over),(-a*(1.+over/b),over))
    wire=cad.Wire.make_polygon([frame.from_local_coords((x+sx*u,y+sy*v,z)) for u,v in local],close=True)
    return cad.Solid.extrude(cad.Face(wire),frame.z_dir*(t+2.*over))


def _require_solid(shape,volume,message):
    if (not hasattr(shape,'solids') or len(shape.solids())!=1 or not shape.is_valid or
            not math.isclose(shape.volume,volume,rel_tol=2.e-8,abs_tol=1.e-8)):
        raise ValueError(message)
    return shape.solids()[0]


def build_perimeter_relief(sketch,base_args,base,args,number,base_number):
    layout=perimeter_layout(sketch,base_args,args,number,base_number)
    solids=tuple(base.solids())
    if not solids:
        raise ValueError('Perimeter relief needs the active flat Base Flange.')
    frame=sketch.plane
    t=layout.thickness
    target=solids[-1]
    expected=target.volume
    current=target
    for corner in layout.corners:
        before=current.volume
        expected-=t*corner.area
        current=_require_solid(current.cut(_cutter(frame,layout,corner)),expected,
                               'A perimeter corner cut did not remove the expected stock.')
        if not math.isclose(before-current.volume,t*corner.area,rel_tol=2.e-6,abs_tol=1.e-9):
            raise ValueError('A perimeter corner cut did not remove the expected stock.')
    spans=(frame.x_dir,frame.y_dir,-frame.x_dir,-frame.y_dir)
    normals=(-frame.y_dir,frame.x_dir,frame.y_dir,-frame.x_dir)
    added_parts=[]
    for bend,span,out in zip(layout.bends,spans,normals,strict=True):
        corner=layout.corners[bend.corner]
        x,y=(a+b for a,b in zip(layout.origin,corner.point,strict=True))
        z=layout.low if bend.sign>0 else layout.low+t
        anchor=frame.from_local_coords((x,y,z))
        normal=frame.z_dir*bend.sign
        def point(across,rise):
            return anchor+out*across+normal*rise
        thickness=t
        angle=math.radians(bend.angle)
        part=bend_return_solid(point,span,bend.start,bend.width,bend.radius,thickness,angle,bend.length)
        if any(part.distance_to(other)<=1.e-7 for other in (*solids[:-1],*added_parts)):
            raise ValueError('A perimeter bend touches another return or body.')
        added_parts.append(part)
        expected+=t*bend.width*(bend.length+(bend.radius+t/2.)*angle)
        current=_require_solid(current.fuse(part),expected,'A perimeter bend did not join the notched sheet.')
    return apply_to_body(base,len(solids)-1,lambda _body:current)


@dataclass(frozen=True)
class PerimeterFlatPatternInput:
    layout: PerimeterLayout
    default_k: float=.5

    @property
    def bend_count(self):
        return 4

    def develop(self,k):
        from UI.model.sheet_flat_pattern import BendGuide,CornerFlatPattern,flat_pattern_parameters

        k=flat_pattern_parameters(k,True,False)['k']
        layout=self.layout
        x,y=layout.stock
        t=layout.thickness
        allowances=tuple(math.radians(b.angle)*(b.radius+k*t) for b in layout.bends)
        extensions=tuple(a+b.length for a,b in zip(allowances,layout.bends,strict=True))
        # Lower-left shifted by left and bottom extensions, preserving all
        # original stock features in a common export frame.
        dx,dy=extensions[3],extensions[0]
        spans=((1.,0.),(0.,1.),(-1.,0.),(0.,-1.))
        normals=((0.,-1.),(1.,0.),(0.,1.),(-1.,0.))
        def location(point):
            return (point[0]+dx,point[1]+dy)
        def advance(point,direction,distance):
            return tuple(a+b*distance for a,b in zip(point,direction,strict=True))
        outline=[]
        arcs=[]
        guides=[]
        for i,(bend,span,out,allowance,ext) in enumerate(zip(
                layout.bends,spans,normals,allowances,extensions,strict=True)):
            corner=layout.corners[i]
            next_corner=layout.corners[(i+1)%4]
            root_start=advance(corner.point,span,bend.start)
            root_end=advance(root_start,span,bend.width)
            # Root start, outside flange, far side, root end.
            outline.extend(location(p) for p in (root_start,advance(root_start,out,ext),
                                                  advance(root_end,out,ext),root_end))
            if next_corner.profile=='rectangle':
                sx,sy=next_corner.signs
                px,py=next_corner.point
                outline.append(location((px-sx*next_corner.x,py-sy*next_corner.y)))
            elif next_corner.profile=='round':
                sx,sy=next_corner.signs
                px,py=next_corner.point
                diagonal=next_corner.x/math.sqrt(2.)
                arcs.append((len(outline)-1,location((px-sx*diagonal,py-sy*diagonal))))
            def guide(d):
                return location(advance(root_start,out,d)),location(advance(root_end,out,d))
            guides.append(BendGuide('positive' if bend.sign>0 else 'negative',
                                    guide(0.),guide(allowance/2.),guide(allowance)))
        holes=tuple((a+dx,b+dy,r) for a,b,r in layout.holes)
        rectangles=tuple((a+dx,b+dy,w,h,ang) for a,b,w,h,ang in layout.rectangles)
        area=x*y-sum(c.area for c in layout.corners)
        area+=sum(b.width*e for b,e in zip(layout.bends,extensions,strict=True))
        area-=sum(math.pi*r*r for _,_,r in holes)
        area-=sum(w*h for _,_,w,h,_ in rectangles)
        return CornerFlatPattern(x+extensions[1]+extensions[3],y+extensions[0]+extensions[2],
                                 area,sum(allowances),tuple(outline),tuple(guides),tuple(arcs),
                                 holes,rectangles,allowances=allowances)

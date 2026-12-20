"""Paper-space primitives and exact projected dimension values."""

from dataclasses import dataclass
import math

from UI.model.drawing_annotation_anchors import finite_pair

TEXT_HEIGHT=2.7
_GAP=1.
_TEXT_EPS=.05


@dataclass(frozen=True)
class SheetText:
    caption: str
    at: tuple[float,float]
    height: float=TEXT_HEIGHT
    alignment: str='middle'

    @property
    def bounds(self):
        span=max(1.,.51*self.height*len(self.caption))
        x,y=self.at
        if self.alignment=='start':
            a,b=x-.4,x+span+.4
        elif self.alignment=='end':
            a,b=x-span-.4,x+.4
        else:
            a,b=x-span*.5-.4,x+span*.5+.4
        return a,b,y-self.height*.72,y+self.height*.72


@dataclass(frozen=True)
class PaperArc:
    center: tuple[float,float]
    radius: float
    start: float
    sweep: float

    def point(self, angle):
        x,y=self.center
        return x+self.radius*math.cos(angle),y+self.radius*math.sin(angle)

    @property
    def bounds(self):
        angles=[self.start,self.start+self.sweep]
        direction=1. if self.sweep>0. else -1.
        for candidate in (0.,math.pi/2.,math.pi,3.*math.pi/2.):
            if ((candidate-self.start)*direction)%math.tau<=abs(self.sweep)+1.e-10:
                angles.append(candidate)
        return _bounds(self.point(a) for a in angles)

    def preview_lines(self):
        steps=max(8,math.ceil(abs(self.sweep)/.075))
        points=tuple(self.point(self.start+self.sweep*i/steps) for i in range(steps+1))
        return tuple(zip(points,points[1:]))



@dataclass(frozen=True)
class PaperAnnotation:
    identity: str
    view: object
    mode: str
    lines: tuple
    texts: tuple[SheetText,...]
    occupied: tuple[float,float,float,float]
    values_mm: tuple[float,...]=()
    ticks: tuple=()
    arcs: tuple[PaperArc,...]=()


def scalar(value,label,low,high):
    if type(value) not in (int,float) or not math.isfinite(value) or not low<=value<=high:
        raise ValueError(f'Invalid {label}.')
    return float(value)


def checked_style(raw):
    if (not isinstance(raw,dict) or set(raw)!={'unit','precision','tolerance'}
            or raw['unit'] not in ('mm','in') or type(raw['precision']) is not int or not 0<=raw['precision']<=5):
        raise ValueError('Choose drawing units and decimal precision from zero to five.')
    t=raw['tolerance']
    if not isinstance(t,dict) or not isinstance(t.get('kind'),str):
        raise ValueError('Invalid drawing tolerance.')
    kind=t['kind']
    if kind=='none' and set(t)=={'kind'}:
        return raw
    if kind=='symmetric' and set(t)=={'kind','amount'}:
        scalar(t['amount'],'symmetric tolerance',1.e-8,20.)
        return raw
    if kind=='deviation' and set(t)=={'kind','plus','minus'}:
        plus=scalar(t['plus'],'upper tolerance',0.,20.)
        minus=scalar(t['minus'],'lower tolerance',0.,20.)
        if plus+minus>0.:
            return raw
    raise ValueError('Use positive tolerance magnitudes; specify at least one nonzero deviation.')


def unit_number(mm,style):
    factor=25.4 if style['unit']=='in' else 1.
    value=mm/factor
    precision=style['precision']
    return f'{0. if abs(value)<.5*10**(-precision) else value:.{precision}f}'


def dimension_caption(mm,style,*,prefix=''):
    number=prefix+unit_number(mm,style)
    t=style['tolerance']
    if t['kind']=='symmetric':
        amount=unit_number(t['amount'],style)
        if float(amount)==0.:
            raise ValueError('Increase decimal precision to show the specified tolerance.')
        number+=f' ±{amount}'
    if t['kind']=='deviation':
        plus,minus=(unit_number(t[key],style) for key in ('plus','minus'))
        if (float(plus)==0. and t['plus']>0.) or (float(minus)==0. and t['minus']>0.):
            raise ValueError('Increase decimal precision to show the specified tolerance.')
        number+=f' +{plus}/−{minus}'
    return f"{number} {style['unit']}"


def _bounds(points):
    positions=tuple(points)
    if not positions:
        raise ValueError('The annotation has no visible paper geometry.')
    return (min(p[0] for p in positions),max(p[0] for p in positions),
            min(p[1] for p in positions),max(p[1] for p in positions))


def _merge(*rectangles):
    return min(r[0] for r in rectangles),max(r[1] for r in rectangles),min(r[2] for r in rectangles),max(r[3] for r in rectangles)


def annotation(identity,view,mode,lines,texts,values=(),ticks=(),arcs=()):
    lines,texts=tuple(lines),tuple(texts)
    guides=[pt for line in lines for pt in line]
    boxes=[text.bounds for text in texts]+[arc.bounds for arc in arcs]
    if guides:
        boxes.append(_bounds(guides))
    return PaperAnnotation(identity,view,mode,lines,texts,_merge(*boxes),tuple(values),tuple(ticks),tuple(arcs))


def _add(p,u,dist):
    return (p[0]+u[0]*dist,p[1]+u[1]*dist)


def _vector(a,b):
    return b[0]-a[0],b[1]-a[1]


def _unit(a,b):
    x,y=_vector(a,b)
    span=math.hypot(x,y)
    if span<.3:
        raise ValueError('Increase the view scale to separate the reviewed dimension anchors.')
    return (x/span,y/span),span


def _arrow(tip,toward,normal,arm):
    foot=_add(tip,toward,arm)
    return ((tip,_add(foot,normal,arm*.36)),(tip,_add(foot,normal,-arm*.36)))


def _witness(p,tip):
    if math.dist(p,tip)<=_GAP+_TEXT_EPS:
        return ()
    u,_=_unit(p,tip)
    return ((_add(p,u,_GAP),_add(tip,u,_GAP)),)


def _dimension_lines(a,b,start,end,normal,caption):
    direction,span=_unit(start,end)
    arm=min(1.7,span*.31)
    left,right=_arrow(start,direction,normal,arm),_arrow(end,(-direction[0],-direction[1]),normal,arm)
    lines=(*_witness(a,start),*_witness(b,end),(start,end),*left,*right)
    mid=((start[0]+end[0])*.5,(start[1]+end[1])*.5)
    # Paper text remains upright even for an aligned diagonal dimension.
    off=3.0+abs(normal[0])*(.28*TEXT_HEIGHT*len(caption))
    return lines,SheetText(caption,_add(mid,normal,off))


def projected_dimension(identity,view,mode,anchors,paper,side,offset,style,view_edges):
    """Dimension a true projection or aligned distance without measuring SVG pixels."""
    a,b=paper
    pa,pb=anchors
    if mode=='aligned':
        if side not in ('near','far'):
            raise ValueError('An aligned dimension needs a side of its local segment.')
        direction,_=_unit(a,b)
        normal=(direction[1],-direction[0]) if side=='near' else (-direction[1],direction[0])
        start,end=_add(a,normal,offset),_add(b,normal,offset)
        value=math.dist(pa.xy,pb.xy)
    elif mode=='horizontal':
        if side not in ('bottom','top'):
            raise ValueError('A horizontal dimension belongs above or below the view.')
        normal=(0.,-1. if side=='bottom' else 1.)
        y=view_edges[2 if side=='bottom' else 3]+normal[1]*offset
        start,end=(a[0],y),(b[0],y)
        value=abs(pa.xy[0]-pb.xy[0])
    else:
        if side not in ('left','right'):
            raise ValueError('A vertical dimension belongs on the left or right of the view.')
        normal=(-1. if side=='left' else 1.,0.)
        x=view_edges[0 if side=='left' else 1]+normal[0]*offset
        start,end=(x,a[1]),(x,b[1])
        value=abs(pa.xy[1]-pb.xy[1])
    if value<=.000001:
        raise ValueError('Choose two distinct anchors in the measured direction.')
    lines,label=_dimension_lines(a,b,start,end,normal,dimension_caption(value,style))
    return annotation(identity,view,mode,lines,(label,),(value,))


def angular_dimension(identity,view,paper,radius,reflex,style):
    if type(reflex) is not bool or style['tolerance']['kind']!='none':
        raise ValueError('Angular annotations show the measured angle without linear tolerances.')
    center,a,b=paper
    u,span_a=_unit(center,a)
    v,span_b=_unit(center,b)
    delta=math.atan2(u[0]*v[1]-u[1]*v[0],u[0]*v[0]+u[1]*v[1])
    start=math.atan2(u[1],u[0])
    if not math.radians(.5)<abs(delta)<math.radians(179.5):
        raise ValueError('Choose two nonparallel visible segments for an angle.')
    if reflex:
        delta-=math.copysign(math.tau,delta)
    ink=PaperArc(center,radius,start,delta)
    first,last=ink.point(start),ink.point(start+delta)
    sign=1. if delta>0. else -1.
    tangent=lambda direction: (-direction[1]*sign,direction[0]*sign)
    ta,tb=tangent(u),tangent(v)
    # Extend the two native straight arms only where the chosen radius is
    # beyond the visible witness segment. No change to source geometry.
    lines=[]
    for arm,span in ((u,span_a),(v,span_b)):
        if radius>span+.2:
            lines.append((_add(center,arm,span+.4),_add(center,arm,radius+1.)))
    lines.extend((*_arrow(first,ta,u,1.35),*_arrow(last,(-tb[0],-tb[1]),v,1.35)))
    middle=start+delta/2.
    value=abs(math.degrees(delta))
    label=SheetText(f"{value:.{style['precision']}f}°",
                    _add(center,(math.cos(middle),math.sin(middle)),radius+3.5))
    return annotation(identity,view,'angle',lines,(label,),(value,),arcs=(ink,))



def _unique_order(anchor_paper,axis):
    ranked=sorted(anchor_paper,key=lambda row:(row[0].xy[axis],row[0].xy[1-axis],row[0].kind))
    if any(abs(a[0].xy[axis]-b[0].xy[axis])<1.e-6 for a,b in zip(ranked,ranked[1:])):
        raise ValueError('Choose anchors with different coordinates along the dimension axis.')
    return ranked


def dimension_series(identity,view,mode,anchors,paper,side,offset,pitch,style,view_edges):
    """Resolve chain/baseline/ordinate series consistently in paper coordinates."""
    axis=0 if side in ('bottom','top') else 1
    direction=-1. if side in ('left','bottom') else 1.
    ranked=_unique_order(zip(anchors,paper),axis)
    datum=(anchors[0],paper[0])
    lines,texts,values=[],[],[]
    if mode=='chain':
        pairs=zip(ranked,ranked[1:])
    elif mode=='baseline':
        pairs=((datum,other) for other in sorted(ranked,key=lambda row:(abs(row[0].xy[axis]-datum[0].xy[axis]),row[0].xy[axis]))
               if other[0]!=datum[0])
    else:
        origin=datum[0].xy[axis]
        if style['tolerance']['kind']!='none':
            raise ValueError('Ordinate dimensions show coordinates without linear tolerances.')
        for i,(anchor,place) in enumerate(ranked):
            dist=anchor.xy[axis]-origin
            values.append(dist)
            marker=view_edges[(2 if side=='bottom' else 3) if axis==0 else (0 if side=='left' else 1)]
            y=marker+direction*(offset+(i%2)*pitch)
            tick=(place[0],y) if axis==0 else (y,place[1])
            lines.extend(_witness(place,tick))
            if axis==0:
                position=(tick[0],tick[1]+direction*3.1)
            else:
                position=(tick[0]+direction*3.1,tick[1])
            caption=unit_number(dist,style)
            if anchor==datum[0]:
                caption='0'+' '+style['unit']
            label=SheetText(caption,position,alignment=('start' if direction>0 else 'end') if axis==1 else 'middle')
            texts.append(label)
        return annotation(identity,view,mode,lines,texts,values)
    for i,((a,pa),(b,pb)) in enumerate(pairs):
        target=projected_dimension(identity,view,'horizontal' if axis==0 else 'vertical',(a,b),(pa,pb),
                                   side,offset+(pitch*i if mode=='baseline' else 0.),style,view_edges)
        lines.extend(target.lines)
        texts.extend(target.texts)
        values.extend(target.values_mm)
    return annotation(identity,view,mode,lines,texts,values)


def circular_dimension(identity,view,mode,anchor,paper,angle,offset,style,scale):
    if anchor.radius is None:
        raise ValueError('A radial annotation needs a visible full circle.')
    r=anchor.radius*scale
    if r<.25:
        raise ValueError('Increase the drawing scale to dimension the reviewed circle.')
    angle=math.radians(angle)
    u=math.cos(angle),math.sin(angle)
    n=-u[1],u[0]
    rim,tip=_add(paper,u,r),_add(paper,u,r+offset)
    arm=min(1.7,.45*r)
    label_align='start' if u[0]>=0 else 'end'
    sign=1. if label_align=='start' else -1.
    shoulder=_add(tip,(sign,0.),5.)
    lines=[(paper,rim),(rim,tip),(tip,shoulder),*_arrow(rim,(-u[0],-u[1]),n,arm)]
    value=anchor.radius
    if mode=='diameter':
        opposite=_add(paper,u,-r)
        lines[0]=(opposite,rim)
        lines.extend(_arrow(opposite,u,n,arm))
        value*=2
    text=SheetText(dimension_caption(value,style,prefix='⌀' if mode=='diameter' else 'R'),
                   (tip[0]+sign,tip[1]+2.7),alignment=label_align)
    return annotation(identity,view,mode,lines,(text,),(value,))


def circular_table(identity,view,anchors,paper,origin,style,position,first_number,prefix):
    """Coordinates are model projection coordinates, not paper or screen units."""
    if style['tolerance']['kind']!='none':
        raise ValueError('Circular tables list measured diameters without tolerances.')
    x,y=finite_pair(position,'table placement',200.)
    ordered=sorted(zip(anchors,paper),key=lambda pair:pair[0].xy)
    rows=[('ID',f"X ({style['unit']})",f"Y ({style['unit']})",f"⌀ ({style['unit']})")]
    values=[]
    origin2=origin.xy
    markers=[]
    for i,(anchor,center) in enumerate(ordered,first_number):
        if anchor.radius is None:
            raise ValueError('Circular tables require complete unambiguous circles.')
        tag=f'{prefix}{i}'
        x_value,y_value=(p-q for p,q in zip(anchor.xy,origin2,strict=True))
        diam=2.*anchor.radius
        rows.append((tag,unit_number(x_value,style),unit_number(y_value,style),unit_number(diam,style)))
        values.extend((x_value,y_value,diam))
        markers.append((center,tag))
    widths=[max(13.,TEXT_HEIGHT*.61*max(len(row[k]) for row in rows)+5.) for k in range(4)]
    xs=[x]
    for width in widths:
        xs.append(xs[-1]+width)
    height=5.5
    lines=[((a,y),(a,y-height*len(rows))) for a in xs]
    texts=[]
    for i,row in enumerate(rows):
        line_y=y-i*height
        lines.append(((xs[0],line_y),(xs[-1],line_y)))
        for k,caption in enumerate(row):
            texts.append(SheetText(caption,((xs[k]+xs[k+1])*.5,line_y-height*.5),height=2.5))
    bottom=y-height*len(rows)
    lines.append(((xs[0],bottom),(xs[-1],bottom)))
    # Locator labels are separated from the table geometry; they deliberately
    # refer to the current view and must not be exported without that view.
    ticks=[]
    for (x_c,y_c),tag in markers:
        ticks.append(SheetText(tag,(x_c,y_c),height=2.35))
    return annotation(identity,view,'table',lines,texts,values,ticks)


def _checked_label(value,limit,required=False):
    if (not isinstance(value,str) or len(value.strip())>limit or (required and not value.strip())
            or any(not ch.isprintable() or ch in '\u2028\u2029' for ch in value)):
        raise ValueError('Enter plain printable text in the drawing title block fields.')
    return value.strip()


def drawing_title_block(identity,base,fields):
    """Fixed bottom-right information frame, without claiming a template standard."""
    if not isinstance(fields,dict) or set(fields)!={'title','number','revision','author','language'}:
        raise ValueError('Invalid drawing title block fields.')
    if fields['language'] not in ('en','ru'):
        raise ValueError('Choose a supported title block language.')
    title=_checked_label(fields['title'],37,required=True)
    number=_checked_label(fields['number'],17)
    revision=_checked_label(fields['revision'],7)
    author=_checked_label(fields['author'],31)
    names=('Название','Обозначение','Ред.','Масштаб','Автор','Лист') if fields['language']=='ru' else (
        'Title','Drawing no.','Rev.','Scale','Drawn by','Sheet')
    from UI.model.drawing_base_view import PAPER_HEIGHT,PAPER_MARGIN,PAPER_WIDTH

    right = PAPER_WIDTH*.5-PAPER_MARGIN
    bottom = -PAPER_HEIGHT*.5+PAPER_MARGIN
    left, top = right-85.,bottom+26.
    lower, upper = bottom+7.5,bottom+15.
    first, second = left+39.,left+58.
    text_x=(left+2.,first+2.,second+2.)
    lines=(( (left,bottom),(right,bottom)),((right,bottom),(right,top)),((right,top),(left,top)),
           ((left,top),(left,bottom)),((left,lower),(right,lower)),((left,upper),(right,upper)),
           ((first,lower),(first,upper)),((second,bottom),(second,upper)))
    texts=[
        SheetText(names[0],(left+2.,top-2.25),height=2.05,alignment='start'),
        SheetText(title,(left+2.,top-6.75),height=3.15,alignment='start'),
    ]
    for label,value,x,y in (
        (names[1],number,text_x[0],upper),(names[2],revision,text_x[1],upper),(names[3],base.scale,text_x[2],upper),
        (names[4],author,text_x[0],lower),(names[5],'1 / 1',text_x[2],lower),
    ):
        texts.append(SheetText(label,(x,y-1.6),height=1.68,alignment='start'))
        if value:
            texts.append(SheetText(value,(x,y-4.9),height=2.28,alignment='start'))
    return annotation(identity,None,'title',lines,texts)



def drawing_note(identity,caption,paper):
    printable=(isinstance(caption,str) and 1<=len(caption.strip())<=64
               and all(ch.isprintable() and ch not in '\u2028\u2029' for ch in caption))
    if not printable:
        raise ValueError('Enter one line of drawing text with at most 64 printable characters.')
    where=finite_pair(paper,'drawing note placement',200.)
    return annotation(identity,None,'note',(),(SheetText(caption.strip(),where,alignment='start'),))

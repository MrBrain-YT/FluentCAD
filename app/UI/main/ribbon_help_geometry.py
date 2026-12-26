"""Original native-command help diagrams for additional Fusion-style actions.

The generators use diagram-space vector geometry, independent of the
document, viewport, or proprietary reference images. Grey shows the
body or supporting geometry; blue highlights the relevant input,
construction or result. Rendering stays in the existing tooltip cache.
"""
import math
from dataclasses import dataclass


def _format(point):
    return ' '.join(f'{v:.3g}' for v in point)


def polyline(*points,closed=False):
    if not points:
        return ''
    return 'M'+_format(points[0])+''.join('L'+_format(p) for p in points[1:])+('Z' if closed else '')


def ellipse(center,rx,ry):
    x,y=center
    return f'M{x-rx:.3g} {y:.3g}a{rx:.3g} {ry:.3g} 0 1 0 {2*rx:.3g} 0a{rx:.3g} {ry:.3g} 0 1 0 {-2*rx:.3g} 0'


def point(center,radius=2.7):
    return ellipse(center,radius,radius)


def arrow(start,end,head=8.):
    dx,dy=(end[i]-start[i] for i in (0,1))
    length=math.hypot(dx,dy)
    if length<=0.:
        return ''
    ux,uy=dx/length,dy/length
    left=(end[0]-head*ux-head*.55*uy,end[1]-head*uy+head*.55*ux)
    right=(end[0]-head*ux+head*.55*uy,end[1]-head*uy-head*.55*ux)
    return polyline(start,end)+' '+polyline(left,end,right)


@dataclass(frozen=True)
class IsoPanel:
    origin: tuple
    width: float
    depth: float

    @property
    def corners(self):
        x,y=self.origin
        return ((x,y),(x+self.width,y-self.width*.33),
                (x+self.width+self.depth,y-self.width*.33+self.depth*.48),
                (x+self.depth,y+self.depth*.48))

    def outline(self):
        return polyline(*self.corners,closed=True)

    def lifted(self,distance):
        x,y=self.origin
        return IsoPanel((x,y-distance),self.width,self.depth)

    def prism(self,height):
        p=self.corners
        upper=self.lifted(height).corners
        return self.outline()+' '+polyline(*upper,closed=True)+' '+ ' '.join(polyline(a,b) for a,b in zip(p,upper))

    def interpolate(self,u,v):
        x,y=self.origin
        return (x+u*self.width+v*self.depth,y-u*self.width*.33+v*self.depth*.48)


def _slot(center,distance,radius):
    x,y=center
    a=x-distance/2.
    b=x+distance/2.
    return (f'M{a} {y-radius}H{b}a{radius} {radius} 0 0 1 0 {2*radius}'
            f'H{a}a{radius} {radius} 0 0 1 0 {-2*radius}Z')


def _spline(controls):
    if len(controls)!=4:
        raise ValueError('A help cubic needs four control points.')
    return 'M'+_format(controls[0])+'C'+' '.join(map(_format,controls[1:]))


def _cubic_at(controls,t):
    weights=((1.-t)**3,3.*t*(1.-t)**2,3.*t*t*(1.-t),t**3)
    return tuple(sum(w*p[axis] for w,p in zip(weights,controls)) for axis in (0,1))


def _circular_positions(center,radius,count):
    return tuple((center[0]+radius*math.cos(-math.pi/2+i*math.tau/count),
                  center[1]+radius*math.sin(-math.pi/2+i*math.tau/count)) for i in range(count))


def _command_diagrams():
    base=IsoPanel((45,78),100,53)
    top=base.lifted(23)
    middle=top.interpolate(.5,.5)
    panel=IsoPanel((47,81),101,51)
    p=panel.corners
    raised=panel.lifted(35)
    center=(125.,65.)
    control=((48.,90.),(73.,17.),(167.,105.),(201.,38.))
    path=_spline(control)
    upper=tuple((x,y-28.) for x,y in control)
    fit=tuple(_cubic_at(control,t) for t in (0.,1./3.,2./3.,1.))
    rectangular=tuple((54+48*i,44+38*j) for j in range(2) for i in range(4))
    radial=_circular_positions(center,36.,6)
    return {
        'revolve': (
            'M125 14V107M64 82a60 19 0 1 0 120 0a60 19 0 1 0-120 0M64 82V42M184 82V42',
            'M125 82H184V42H125Z M64 42a60 19 0 1 0 120 0a60 19 0 1 0-120 0 '+arrow((157,18),(176,27))),
        'hole': (base.prism(23),ellipse(middle,16.,8.)+' '+arrow((middle[0],middle[1]-27),middle)),
        'chamfer_selected': ('M55 92V26H176V92Z M55 92H197V47L176 26 M197 92V47',
                             'M136 26L176 66V92 M136 26L157 47L197 47'),
        'shell': (base.prism(31),IsoPanel((61,44),77,31).outline()+' M61 44V67M138 19V42M169 34V57'),
        'combine': (IsoPanel((43,76),87,42).prism(25)+' '+IsoPanel((94,59),91,38).prism(24),
                    polyline((94,59),(130,47),(172,67),(136,79),closed=True)+' '+arrow((210,79),(177,79))),
        'split_face': (base.prism(23),polyline(top.interpolate(.5,0),top.interpolate(.5,1))+' '+arrow((125,13),(125,37))),
        'split_body': (base.prism(35),' '+IsoPanel((34,55),135,68).outline()+' '+arrow((191,25),(191,53))),
        'offset_face': (base.prism(23),top.lifted(14).outline()+' '+arrow((middle[0],middle[1]),(middle[0],middle[1]-14))),
        'replace_face': (base.prism(23),polyline((45,50),(145,9),(198,37),(98,65),closed=True)+' '+arrow((97,44),(97,26))),
        'rib': (panel.prism(14)+' '+IsoPanel((141,78),49,34).prism(40),
                'M76 64Q94 45 148 24V43Q103 61 76 81Z'),
        'web': (panel.prism(10),'M75 64Q122 28 174 57V85Q122 57 75 92Z '+arrow((120,42),(120,16))),
        'thread': ('M93 20a35 12 0 1 0 70 0a35 12 0 1 0-70 0M93 20v69a35 12 0 1 0 70 0V20',
                   'M93 34c8 12 60 17 70 5M93 48c8 12 60 17 70 5M93 62c8 12 60 17 70 5M93 76c8 12 60 17 70 5'),
        'plane': (base.prism(18),base.lifted(36).outline()+' '+arrow((middle[0],middle[1]+5),(middle[0],middle[1]-13))),
        'plane_three_points': (panel.outline(),
                               ' '.join(point(q,4.) for q in (p[0],p[1],p[3]))),
        'plane_angle': (panel.outline()+' M61 73L163 34',
                        polyline((61,73),(163,34),(175,11),(73,51),closed=True)+' M73 88Q91 86 91 61'),
        'axis_two_points': (point((53,91),4.)+' '+point((190,29),4.),
                            polyline((32,101),(209,19))),
        'offset_surface': (panel.outline(),raised.outline()+' '+arrow(panel.interpolate(.5,.5),raised.interpolate(.5,.5))),
        'surface_thicken': (panel.outline(),panel.lifted(12).outline()+' '+polyline(p[0],panel.lifted(12).corners[0])+' '+polyline(p[3],panel.lifted(12).corners[3])),
        'surface_stitch_shell': (polyline((42,83),(98,22),(126,47),(69,108),closed=True)+' '+
                                 polyline((131,47),(182,20),(208,68),(155,94),closed=True),
                                 polyline((126,47),(69,108))+' '+arrow((153,44),(132,44))),
        'surface_stitch_manifold': (panel.prism(28),polyline(*panel.lifted(28).corners,closed=True)+' '+
                                     polyline(panel.corners[0],panel.lifted(28).corners[0])),
        'sheet_edge_flange': (panel.outline()+' '+polyline(p[0],p[1]),
                              polyline(p[1],(p[1][0],p[1][1]-39),(p[2][0],p[2][1]-39),p[2],closed=True)),
        'sheet_hem': ('M40 89H178V78H40','M178 78Q200 78 200 59Q200 40 178 40H113V51H178Q189 51 189 59Q189 67 178 67H113'),
        'sheet_flat_pattern': ('M37 78V31L88 52V72L110 80M37 78L88 100l22-20',
                               polyline((139,36),(222,36),(222,91),(139,91),closed=True)+' M171 36V91M195 36V91 '+arrow((111,64),(134,64))),
        'center_rectangle': ('M125 16V108M39 62H211',
                             polyline((65,30),(185,30),(185,94),(65,94),closed=True)+' '+point((125,62),3.8)+' '+point((185,94))),
        'slot': (polyline((77,65),(173,65)),_slot((125.,65.),96.,20.)+' '+point((77,65))+' '+point((173,65))),
        'slot_overall': (_slot((125.,65.),96.,20.),arrow((53,99),(197,99))+' '+arrow((197,99),(53,99))+' M53 84V106M197 84V106'),
        'fit_spline': (polyline(*fit),path+' '+' '.join(point(q) for q in fit)),
        'control_point_spline': (polyline(*control),path+' '+' '.join(point(q) for q in control)),
        'project_vertex_surface': (panel.outline()+' '+raised.outline(),
                                   point(raised.corners[1])+ ' '+point(p[1])+' '+arrow(raised.corners[1],p[1])),
        'project_surface': (panel.outline()+' '+_spline(upper),path+' '+arrow((91,38),(91,71))+' '+arrow((167,51),(167,74))),
        'intersection_curve': (panel.outline()+' '+polyline((102,103),(102,17),(154,40),(154,97),closed=True),
                               polyline((102,62),(154,87))+' '+point((102,62))+' '+point((154,87))),
        'project': (panel.outline()+' '+raised.outline(),polyline(raised.corners[0],raised.corners[1])+' '+polyline(p[0],p[1])+' '+arrow(raised.corners[1],p[1])),
        'dimension_angle': (polyline((61,91),(124,91),(187,35)), 'M156 91A32 32 0 0 0 148 70 '+arrow((156,91),(153,80),5.)),
        'dimension_radius': (ellipse((125,65),42,42),arrow((125,65),(155,35))+' '+point((125,65))),
        'dimension_distance': (polyline((48,42),(202,42))+' M48 42V93M202 42V93',
                               arrow((50,85),(200,85))+' '+arrow((200,85),(50,85))),
        'rectangular_pattern': (' '.join(ellipse(q,11.,8.) for q in rectangular),
                                ellipse(rectangular[0],11.,8.)+' '+arrow((54,18),(198,18))+' '+arrow((26,44),(26,82))),
        'circular_pattern': (ellipse(center,36,36)+' '+' '.join(ellipse(q,9.,5.) for q in radial),
                             point(center,3.)+' '+ellipse(radial[0],9.,5.)+' M125 17A48 48 0 0 1 173 65 '+arrow((172,52),(173,65))),
        'rigid_joint_aligned': (IsoPanel((36,76),75,42).prism(26)+' '+IsoPanel((142,62),56,34).prism(23),
                                point((115,53),5.)+' '+point((142,39),5.)+' '+arrow((141,39),(118,51))),
        'revolute_joint_circle': ('M63 81a26 12 0 1 0 52 0a26 12 0 1 0-52 0 M63 81V38M115 81V38 M63 38a26 12 0 1 0 52 0a26 12 0 1 0-52 0',
                                  'M89 10V104 M58 25A36 20 0 1 1 121 29 '+arrow((120,20),(121,29))),
        'slider_joint_axis': (polyline((38,83),(213,25))+' '+IsoPanel((93,76),55,34).prism(22),
                              arrow((134,81),(190,62))+' '+arrow((133,82),(77,100))),
    }


DIAGRAMS=_command_diagrams()

HELP={
    'revolve': ('Choose a planar profile and axis. Set the angle, or choose a reviewed stopping object.', 'Выберите плоский профиль и ось. Задайте угол или поддерживаемый ограничивающий объект.'),
    'hole': ('Select a planar face and hole position. Choose the diameter, depth and supported hole style.', 'Выберите плоскую грань и положение отверстия. Задайте диаметр, глубину и поддерживаемый тип.'),
    'chamfer_selected': ('Select edges and set the chamfer distance or supported angle.', 'Выберите рёбра и задайте расстояние фаски или поддерживаемый угол.'),
    'shell': ('Select faces to remove and set wall thickness. The remaining solid is hollowed.', 'Выберите удаляемые грани и толщину стенок. Оставшееся тело становится полым.'),
    'combine': ('Choose a target body and tool bodies. Join, cut or intersect them; optionally keep the tools.', 'Выберите целевое тело и тела-инструменты. Объедините, вырежьте или пересеките их; инструменты можно сохранить.'),
    'split_face': ('Choose faces and a supported splitting curve or surface. The face is divided without separating the body.', 'Выберите грани и поддерживаемую разделяющую кривую или поверхность. Грань делится без разделения тела.'),
    'split_body': ('Select bodies and a splitting plane or surface. Keep the resulting solid regions.', 'Выберите тела и разделяющую плоскость или поверхность. Сохраните полученные объёмные области.'),
    'offset_face': ('Choose faces and a signed normal offset. Preview how neighboring faces reconnect.', 'Выберите грани и смещение по нормали со знаком. Проверьте перестроение соседних граней.'),
    'replace_face': ('Select a face and replacement support. Reviewed neighboring faces are extended or trimmed to meet it.', 'Выберите грань и заменяющую поверхность. Поддерживаемые соседние грани продлеваются или обрезаются до неё.'),
    'rib': ('Choose an open sketch curve, in-plane direction and thickness. Distance or To Next controls its reach.', 'Выберите открытую кривую, направление в плоскости и толщину. Расстояние или «До следующего» ограничивает ребро.'),
    'web': ('Choose an open sketch chain and thickness; extend perpendicular to the sketch plane.', 'Выберите открытую цепочку и толщину; вытяните стенку перпендикулярно плоскости эскиза.'),
    'thread': ('Select a supported cylindrical face, then a thread family and size. Modeled geometry is limited to supported cases.', 'Выберите поддерживаемую цилиндрическую грань, затем тип и размер резьбы. Моделирование доступно для поддерживаемых случаев.'),
    'plane': ('Offset a base plane or planar face by a signed distance.', 'Сместите базовую плоскость или плоскую грань на расстояние со знаком.'),
    'plane_three_points': ('Select three non-collinear points to define a construction plane.', 'Выберите три точки, не лежащие на одной прямой, чтобы задать вспомогательную плоскость.'),
    'plane_angle': ('Choose a straight axis and reference plane. Enter the angle about the axis.', 'Выберите прямую ось и опорную плоскость. Введите угол поворота вокруг оси.'),
    'axis_two_points': ('Select two different points to define a construction axis.', 'Выберите две различные точки для построения вспомогательной оси.'),
    'offset_surface': ('Choose a supported face or surface and enter the signed offset. The result remains a surface.', 'Выберите поддерживаемую грань или поверхность и смещение со знаком. Результат остаётся поверхностью.'),
    'surface_thicken': ('Choose a supported surface and positive thickness to create a solid.', 'Выберите поддерживаемую поверхность и положительную толщину для создания объёмного тела.'),
    'surface_stitch_shell': ('Select adjoining surface faces. Their matched boundaries are sewn into one open shell.', 'Выберите смежные поверхности. Совпадающие границы сшиваются в одну открытую оболочку.'),
    'surface_stitch_manifold': ('Select surfaces that enclose one valid manifold volume. Stitch creates a solid only when the enclosure is complete.', 'Выберите поверхности, замыкающие один корректный объём. Сшивка создаёт тело только при замкнутой оболочке.'),
    'sheet_edge_flange': ('Choose a sheet edge, flange length, bend angle and placement.', 'Выберите кромку листа, длину отгиба, угол гиба и положение.'),
    'sheet_hem': ('Choose a sheet edge and hem type. Review bend radius and return length before applying.', 'Выберите кромку листа и вид подгиба. Проверьте радиус гиба и длину возврата перед применением.'),
    'sheet_flat_pattern': ('Choose a sheet body to review the flattened cutting outline and bend lines.', 'Выберите листовое тело для просмотра развёрнутого контура реза и линий гиба.'),
    'center_rectangle': ('Pick the center, then a corner. Snap the center to the sketch origin if needed.', 'Выберите центр, затем угол. При необходимости привяжите центр к началу координат эскиза.'),
    'slot': ('Pick the two end-arc centers, then set the slot width.', 'Выберите центры двух торцевых дуг, затем задайте ширину паза.'),
    'slot_overall': ('Set the overall endpoints and width, including the round slot ends.', 'Задайте общие конечные точки и ширину с учётом закруглённых торцов паза.'),
    'fit_spline': ('Pick fit points through which the spline passes. Edit tangents where available.', 'Укажите точки, через которые проходит сплайн. Редактируйте касательные, где это доступно.'),
    'control_point_spline': ('Set a control polygon to shape the spline. Interior control points need not lie on the curve.', 'Задайте управляющий многоугольник сплайна. Внутренние управляющие точки не обязаны лежать на кривой.'),
    'project_vertex_surface': ('Choose one solid, its vertex and a planar target face. Review the exact closest point before applying.', 'Выберите одно тело, его вершину и плоскую грань. Проверьте точную ближайшую точку перед применением.'),
    'project_surface': ('Choose a named source curve and target face. Select Face Normal, Along Vector or Closest Point for the supported geometry.', 'Выберите именованную исходную кривую и целевую грань. Задайте нормаль, вектор или ближайшие точки для поддерживаемой геометрии.'),
    'intersection_curve': ('Choose the supported source curve and target face. Preview the exact spatial intersection before linking.', 'Выберите поддерживаемую исходную кривую и целевую грань. Проверьте точное пространственное пересечение перед связыванием.'),
    'project': ('Bring selected earlier geometry into the active sketch as a linked reference.', 'Перенесите выбранную ранее созданную геометрию в текущий эскиз как связанную ссылку.'),
    'dimension_angle': ('Choose two lines or a supported arc angle. Enter a value directly at the dimension.', 'Выберите две линии или поддерживаемый угол дуги. Введите значение прямо у размера.'),
    'dimension_radius': ('Select a circle or arc. Set its radius directly at the dimension.', 'Выберите окружность или дугу. Задайте радиус непосредственно у размера.'),
    'dimension_distance': ('Select endpoints or a supported edge and enter the distance.', 'Выберите конечные точки или поддерживаемое ребро и введите расстояние.'),
    'rectangular_pattern': ('Select objects and directions. Specify quantity and spacing; review individual instances.', 'Выберите объекты и направления. Задайте количество и шаг; проверьте отдельные экземпляры.'),
    'circular_pattern': ('Select objects and axis or center. Set the quantity and angular extent.', 'Выберите объекты и ось или центр. Задайте количество и угловой диапазон.'),
    'rigid_joint_aligned': ('Select joint origins on two different occurrences. Rigid Joint holds their relative pose.', 'Выберите начала соединения на двух разных экземплярах. Жёсткое соединение сохраняет их взаимное положение.'),
    'revolute_joint_circle': ('Choose compatible circular joint references. Rotation is allowed around their aligned axis.', 'Выберите совместимые круговые опоры соединения. Разрешено вращение вокруг совмещённой оси.'),
    'slider_joint_axis': ('Choose compatible references for the sliding axis. The relative translation is restricted to that axis.', 'Выберите совместимые опоры оси скольжения. Относительное перемещение ограничено этой осью.'),
}

if set(DIAGRAMS)!=set(HELP):
    raise RuntimeError('Each expanded native command help requires a diagram and explanation.')

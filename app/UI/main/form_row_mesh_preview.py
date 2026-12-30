"""Display only original independently authored row controls and actual native face."""
from pyvista import PolyData
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.form_plane import form_chart,cage_selection


class FormRowMeshPreview:
    def __init__(self,plotter,token):
        self.plotter,self.token=plotter,token
        self.actors={};self.sites={};self.chart=None
        self.selected=self.hovered=None
        self.mode='frame'

    def _remove(self,key):
        if pair:=self.actors.pop(key,None):
            name,actor=pair
            if self.plotter.actors.get(name) is actor:
                self.plotter.remove_actor(actor,render=False)

    def reset(self):
        for key in tuple(self.actors):self._remove(key)
        self.sites={};self.chart=None;self.selected=self.hovered=None

    def _add(self,key,mesh,**style):
        self._remove(key)
        name=f'form-row-mesh-{key}-{self.token}'
        actor=self.plotter.add_mesh(mesh,name=name,pickable=False,reset_camera=False,render=False,**style)
        self.actors[key]=(name,actor)
        return actor

    def show(self,face,args,frame,mode):
        chart=form_chart(args)
        def world(point):return tuple(point if frame is None else frame.from_local_coords(point))
        sites={(r,i):world(point) for r,row in enumerate(chart.control_rows) for i,point in enumerate(row)}
        indices={key:index for index,key in enumerate(sites)}
        lines=[]
        for r,row in enumerate(chart.control_rows):
            for i in range(len(row)-1):lines.extend((2,indices[r,i],indices[r,i+1]))
            if r+1<len(chart.control_rows):
                # Connect only surviving equal authored parameter stations;
                # a locally inserted end is not a fabricated tensor column.
                for i,u in enumerate(chart.control_u_positions[r]):
                    for j,v in enumerate(chart.control_u_positions[r+1]):
                        if abs(u-v)<=1.e-10:lines.extend((2,indices[r,i],indices[r+1,j]))
        points=list(sites.values())
        cage=PolyData(points,lines=lines)
        surface=b123d_to_pro_mesh(face)
        self.reset();self.chart,self.sites=chart,sites
        try:
            self._add('surface',surface,color='#f4a62a',opacity=.78)
            self._add('cage',cage,color='#c5a889',line_width=2.,lighting=False)
            self._add('controls',PolyData(points),color='#f2ce65',point_size=7.,render_points_as_spheres=True,lighting=False)
            self.set_mode(mode)
        except (ValueError,RuntimeError):
            self.reset();raise

    def set_mode(self,mode):
        if mode not in ('cage','frame','smooth'):raise ValueError('Choose a Form display mode.')
        self.mode=mode
        for key,(_,actor) in self.actors.items():
            actor.SetVisibility(mode!='cage' if key=='surface' else mode!='smooth')
        if mode=='smooth':self.mark_hover(None)

    def mark_hover(self,key):
        if key==self.hovered:return
        self.hovered=key;self._remove('hover')
        if key in self.sites and self.mode!='smooth':
            self._add('hover',PolyData([self.sites[key]]),color='#fff59d',point_size=13.,
                render_points_as_spheres=True,lighting=False).UseBoundsOff()
        self.plotter.render()

    def mark_selected(self,key,mode):
        self.selected=key;self._remove('selected')
        if key in self.sites:
            selection=cage_selection(self.chart,*key,mode)
            actor=self._add('selected',PolyData([self.sites[k] for k in selection]),color='#55dbcc',point_size=11.,
                render_points_as_spheres=True,lighting=False)
            actor.UseBoundsOff();actor.SetVisibility(self.mode!='smooth')
        self.plotter.render()

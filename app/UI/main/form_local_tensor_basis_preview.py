"""Actual native surface and surviving authored controls; no derived-net picks."""
from pyvista import PolyData

from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.form_plane import form_chart


class LocalTensorBasisPreview:
    def __init__(self,plotter,token):
        self.plotter,self.token=plotter,token
        self.actors={};self.sites={};self.mode='frame';self.selected=None

    def _remove(self,key):
        if pair:=self.actors.pop(key,None):
            name,actor=pair
            if self.plotter.actors.get(name) is actor:self.plotter.remove_actor(actor,render=False)

    def reset(self):
        for key in tuple(self.actors):self._remove(key)
        self.sites={};self.selected=None

    def _add(self,key,mesh,**style):
        self._remove(key)
        name=f'form-local-tensor-{key}-{self.token}'
        actor=self.plotter.add_mesh(mesh,name=name,pickable=False,reset_camera=False,render=False,**style)
        self.actors[key]=(name,actor);return actor

    def show(self,face,args,frame,mode):
        chart=form_chart(args);local=chart.local_tensor_basis;mesh=chart.local_tensor_mesh
        splits=mesh.splits if mesh is not None else (local,) if local is not None else ()
        parents={split.parent for split in splits}
        def world(point):return tuple(point if frame is None else frame.from_local_coords(point))
        remaining={('base',j,i):world(point) for j,row in enumerate(chart.control_rows) for i,point in enumerate(row)
                   if (j,i) not in parents}
        children={('child',*split.parent,i) if mesh is not None else ('child',i):world(child.point)
                  for split in splits for i,child in enumerate(split.children)}
        indices={key:index for index,key in enumerate(remaining)};lines=[]
        for key,index in indices.items():
            _,j,i=key
            for other in (('base',j+1,i),('base',j,i+1)):
                if other in indices:lines.extend((2,index,indices[other]))
        points=list(remaining.values());surface=b123d_to_pro_mesh(face)
        self.reset();self.sites={**remaining,**children}
        try:
            self._add('surface',surface,color='#f4a62a',opacity=.78)
            self._add('cage',PolyData(points,lines=lines),color='#c5a889',line_width=2.,lighting=False)
            self._add('base',PolyData(points),color='#f2ce65',point_size=7.,render_points_as_spheres=True,lighting=False)
            if children:
                self._add('children',PolyData(list(children.values())),color='#6bdde8',point_size=11.,
                          render_points_as_spheres=True,lighting=False).UseBoundsOff()
            self.set_mode(mode)
        except (ValueError,RuntimeError):self.reset();raise

    def set_mode(self,mode):
        if mode not in ('cage','frame','smooth'):raise ValueError('Choose a Form display mode.')
        self.mode=mode
        for key,(_,actor) in self.actors.items():actor.SetVisibility(mode!='cage' if key=='surface' else mode!='smooth')

    def mark(self,key):
        self.selected=key;self._remove('selected')
        if key in self.sites:
            actor=self._add('selected',PolyData([self.sites[key]]),color='#fff59d',point_size=16.,
                            render_points_as_spheres=True,lighting=False)
            actor.UseBoundsOff();actor.SetVisibility(self.mode!='smooth')

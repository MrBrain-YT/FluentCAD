"""Show only original T-mesh anchors and edges, never derived tensor picks."""
from pyvista import PolyData

from UI.main.form_local_tensor_basis_preview import LocalTensorBasisPreview
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.form_plane import form_chart


class TMeshPreview(LocalTensorBasisPreview):
    def show(self,face,args,frame,mode):
        chart=form_chart(args)
        if chart.t_mesh is None:
            super().show(face,args,frame,mode)
            return
        mesh=chart.t_mesh
        def world(point):return tuple(point if frame is None else frame.from_local_coords(point))
        sites={anchor.index:world(anchor.point) for anchor in mesh.anchors}
        indices={key:index for index,key in enumerate(sites)}
        lines=[value for a,b in mesh.edges for value in (2,indices[a],indices[b])]
        points=list(sites.values());surface=b123d_to_pro_mesh(face)
        self.reset();self.sites=sites
        try:
            self._add('surface',surface,color='#f4a62a',opacity=.78)
            self._add('cage',PolyData(points,lines=lines),color='#c5a889',line_width=2.,lighting=False)
            self._add('base',PolyData(points),color='#f2ce65',point_size=7.,render_points_as_spheres=True,lighting=False)
            if mesh.junctions:
                self._add('junctions',PolyData([sites[key] for key in mesh.junctions]),color='#6bdde8',point_size=11.,
                          render_points_as_spheres=True,lighting=False).UseBoundsOff()
            self.set_mode(mode)
        except (ValueError,RuntimeError):self.reset();raise

"""Display the authored cage separately from the verified native surface."""

from pyvista import PolyData

from UI.main.form_local_tensor_basis_preview import LocalTensorBasisPreview
from UI.main.form_t_mesh_editor import cage_faces, selected_anchors
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.form_plane import form_chart


class TMeshPreview(LocalTensorBasisPreview):
    def __init__(self, plotter, token):
        super().__init__(plotter, token)
        self.reset()

    def reset(self):
        super().reset()
        self.chart = None
        self.elements = {}
        self.triangles = ()
        self.hovered = None
        self.selection = ()

    def show(self, face, args, frame, mode):
        chart = form_chart(args)
        mesh = chart.t_mesh

        def world(point):
            return tuple(point if frame is None else frame.from_local_coords(point))

        if mesh:
            sites = {anchor.index: world(anchor.point) for anchor in mesh.anchors}
            edges = mesh.edges
        else:
            # Regular control slots correspond to knot indices starting at 2.
            sites = {(i + 2, j + 2): world(point) for j, row in enumerate(chart.control_rows)
                     for i, point in enumerate(row)}
            edges = tuple(((i, j), key) for i, j in sites
                          for key in ((i + 1, j), (i, j + 1)) if key in sites)
        indices = {key: index for index, key in enumerate(sites)}
        lines = [value for a, b in edges for value in (2, indices[a], indices[b])]
        faces = cage_faces(edges)
        polygons = [n for ring in faces for n in (len(ring), *(indices[key] for key in ring))]
        points = list(sites.values())
        box = PolyData(points, faces=polygons)
        # Match the triangles that VTK draws for a non-planar polygon. IDs
        # of its internal diagonals are never exposed to the edge picker.
        box.cell_data['control_face'] = list(range(len(faces)))
        triangles = box.triangulate()
        keys = tuple(sites)
        hit_map = tuple((faces[int(index)], tuple(keys[k] for k in ids))
                        for index, ids in zip(triangles.cell_data['control_face'],
                                              triangles.regular_faces, strict=True))
        surface = b123d_to_pro_mesh(face)
        self.reset()
        self.chart, self.sites, self.triangles = chart, sites, hit_map
        self.elements = {'vertex': tuple((key,) for key in sites), 'edge': edges, 'face': faces}
        try:
            self._add('surface', surface, color='#f4a62a', smooth_shading=True)
            if chart.holes:
                # The support cage remains editable across a trim. Highlight
                # the actual cut boundary on the surface in both cage modes.
                rim_points, rim_lines = [], []
                for wire in face.inner_wires():
                    for edge in wire.edges():
                        start = len(rim_points)
                        rim_points.extend(tuple(edge.position_at(k / 24)) for k in range(25))
                        rim_lines.extend((25, *range(start, start + 25)))
                rim = self._add('cutouts', PolyData(rim_points, lines=rim_lines),
                                color='#44f1c0', line_width=3., lighting=False)
                rim.UseBoundsOff()
            solid = self._add('box', box, color='#bd8754', smooth_shading=False)
            solid.GetProperty().SetInterpolationToFlat()
            # Keep points, edges and selected faces visible on flat cages
            # without changing any coordinates or the camera.
            if mapper := solid.GetMapper():
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(1., 2.)
            self._add('cage', PolyData(points, lines=lines), color='#ffe2aa', line_width=2., lighting=False)
            # Use screen-sized point primitives. VTK's sphere impostors can
            # disappear on a shallow clipping range, even with visible actors.
            self._add('base', PolyData(points), color='#f2ce65', point_size=7.,
                      style='points', render_points_as_spheres=False, lighting=False)
            if mesh and mesh.junctions:
                self._add('junctions', PolyData([sites[key] for key in mesh.junctions]), color='#6bdde8',
                          point_size=11., style='points', render_points_as_spheres=False, lighting=False).UseBoundsOff()
            self.set_mode(mode)
        except (ValueError, RuntimeError):
            self.reset()
            raise

    def set_mode(self, mode):
        if mode not in ('cage', 'frame', 'smooth'):
            raise ValueError('Choose a Form display mode.')
        self.mode = mode
        self.mark_hover(None)
        for key, (_, actor) in self.actors.items():
            if key == 'surface':
                actor.SetVisibility(mode != 'cage')
                actor.GetProperty().SetOpacity(.64 if mode == 'frame' else 1.)
            elif key == 'box':
                actor.SetVisibility(mode == 'cage')
            else:
                actor.SetVisibility(mode != 'smooth')

    def _highlight(self, name, elements, color, size):
        for suffix in ('', '_lines', '_faces'):
            self._remove(name + suffix)
        if not elements:
            return
        keys = selected_anchors(elements)
        points = [self.sites[key] for key in keys]
        indices = {key: index for index, key in enumerate(keys)}
        lines, faces = [], []
        for element in elements:
            ids = [indices[key] for key in element]
            if len(ids) == 2:
                lines.extend((2, *ids))
            elif len(ids) > 2:
                lines.extend((len(ids) + 1, *ids, ids[0]))
                faces.extend((len(ids), *ids))

        def add(suffix, geometry, **style):
            actor = self._add(name + suffix, geometry, color=color, lighting=False, **style)
            actor.UseBoundsOff()
            actor.SetVisibility(self.mode != 'smooth')

        add('', PolyData(points), point_size=size, style='points', render_points_as_spheres=False)
        if lines:
            add('_lines', PolyData(points, lines=lines), line_width=5.)
        if faces:
            add('_faces', PolyData(points, faces=faces), opacity=.42)

    def mark_hover(self, element):
        if self.hovered != element:
            self.hovered = element
            self._highlight('hover', (element,) if element else (), '#a9ffbf', 13.)

    def mark_selection(self, elements):
        self.selection = elements
        self.selected = elements[0][0] if elements and len(elements[0]) == 1 else None
        self._highlight('selected', elements, '#fff59d', 16.)

    def mark(self, key):
        self.mark_selection(((key,),) if key in self.sites else ())

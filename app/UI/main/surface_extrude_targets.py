"""Named, stable, explicitly chosen targets for the Surface Extrude panel."""
import build123d as cad

from UI.model.surface_body import SurfaceBody
from UI.model.surface_extrude_target import EXTRUDE_SOLID_KINDS, extrude_target_reference


def available_extrusion_targets(owner, graph, source, editing, extent, chain, segment_key, translate):
    manager = owner.action_manager
    scene = getattr(owner, 'surface_body_scene', None)
    existing_target = (extent or {}).get('target', {})
    existing = existing_target.get('feature_id')
    sketch = graph.results[source]
    curves = dict(sketch.projectable_curves)
    curve_keys = tuple(row['key'] for row in chain['segments']) if chain is not None else (segment_key,)
    lines = all(key in curves and curves[key].geom_type == cad.GeomType.LINE for key in curve_keys)
    rows = []
    for index, feature in enumerate(graph.features, 1):
        key = feature.id
        if editing is not None and key == editing.id:
            break
        result = graph.results.get(key)
        if feature.kind == 'datum_plane' and isinstance(result, cad.Plane):
            if key != existing and key not in manager.visible_datum_planes:
                continue
            normal, origin = result.z_dir, result.origin
            template = '{name} (construction plane, {index})'
            kind = 'plane'
        elif isinstance(result, SurfaceBody) and result.face.geom_type == cad.GeomType.PLANE:
            if key != existing and (scene is None or scene.selection_source(graph, key) is None):
                continue
            normal, origin = result.face.normal_at(), result.face.center()
            template = '{name} (planar surface, {index})'
            kind = 'face'
        else:
            continue
        # Select the exact chart appropriate to the current generator types.
        # A tilted target still requires a complete extent proof on review.
        if key == existing:
            kind = existing_target['kind']
        elif normal.cross(sketch.plane.z_dir).length > 1.e-9:
            if abs(normal.dot(sketch.plane.z_dir)) < 1.e-5:
                continue
            template = ('{name} (angled construction plane, {index})' if kind == 'plane'
                        else '{name} (angled planar surface, {index})')
            kind = ('angled_' if lines else 'ruled_') + kind
        elif abs((origin - sketch.plane.origin).dot(sketch.plane.z_dir)) < 1.e-7:
            continue
        label = translate(template).format(name=feature.name, index=index)
        rows.append((label, extrude_target_reference(kind, key)))
    if existing_target.get('kind') in EXTRUDE_SOLID_KINDS:
        label = translate('Saved solid face on {name}').format(name=graph.feature_name(existing))
        rows.append((label, existing_target))
    return tuple(rows)


class SurfaceExtrudeSolidPicker:
    """Transaction-local selection of a finite face on the displayed stock."""

    def __init__(self, owner, graph, sketch_id, editing, chain, segment_key, current, translate):
        self.manager, self.graph = owner.action_manager, graph
        self.sketch = graph.results[sketch_id]
        self.current, self.translate = current, translate
        keys = tuple(row['key'] for row in chain['segments']) if chain is not None else (segment_key,)
        source_curves = dict(self.sketch.projectable_curves)
        self.lines = all(key in source_curves and source_curves[key].geom_type == cad.GeomType.LINE for key in keys)
        self.shape = graph.latest_solid
        self.identity = graph.latest_solid_id
        self.available = self.shape is not None and self.shape is self.manager.current_part
        if editing is not None:
            order = {feature.id: index for index, feature in enumerate(graph.features)}
            self.available &= order.get(self.identity, len(order)) < order[editing.id]
        self.dialog = None
        self.callback = self.scene_click

    def attach(self, dialog):
        self.dialog = dialog
        dialog.pick_solid_face.toggled.connect(self.toggle)

    def toggle(self, checked):
        manager = self.manager
        if not checked:
            self.release()
            return
        if not self.available or not self.current() or manager.interaction_locked:
            self.dialog.pick_solid_face.setChecked(False)
            return
        manager.operation_scene_click = self.callback
        manager.interaction_locked = True
        self.dialog.clear_review()
        self.dialog.message.setText(self.translate('Click a planar face on the visible solid.'))
        if (focus := getattr(manager.plotter, 'setFocus', None)) is not None:
            focus()

    def release(self):
        manager = self.manager
        if manager.operation_scene_click is self.callback:
            manager.operation_scene_click = None
            manager.interaction_locked = False

    def scene_click(self):
        from UI.model.surface_extrude_target import make_extrude_solid_target

        if not self.current() or self.manager.current_part is not self.shape:
            self.dialog.pick_solid_face.setChecked(False)
            return False
        try:
            _, index = self.manager.pick_extrusion_target('face')
            faces = self.shape.faces()
            if type(index) is not int or not 0 <= index < len(faces):
                raise ValueError('Click a planar face on the visible solid.')
            face = faces[index]
            if face.geom_type != cad.GeomType.PLANE:
                raise ValueError('The solid target needs a persistent, unique body-local planar face.')
            z = self.sketch.plane.z_dir
            normal = face.normal_at()
            if z.cross(normal).length <= 1.e-9:
                kind = 'solid_face'
            elif abs(z.dot(normal)) >= 1.e-5:
                kind = 'angled_solid_face' if self.lines else 'ruled_solid_face'
            else:
                raise ValueError('The sketch normal does not meet the target plane at a usable angle.')
            record = make_extrude_solid_target(kind, self.graph, index)
        except (ValueError, RuntimeError, IndexError) as exc:
            self.dialog.message.setText(self.translate(str(exc)))
            return False
        self.dialog.pick_solid_face.setChecked(False)
        label = self.translate('Solid face {index} on {name}').format(
            name=self.graph.feature_name(self.identity), index=index + 1)
        self.dialog.replace_picked_solid(label, record)
        return True

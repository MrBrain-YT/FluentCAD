"""One serial OCCT session. No viewport, user settings or cloud credentials."""
import hashlib
import json
import sys
from pathlib import Path

import build123d as cad
import numpy as np
from OCP.TopoDS import TopoDS

from UI.model.extrusion_builder import ExtrusionBuilder
from UI.model.ModelConverter import CAD_SOURCE, b123d_to_pro_mesh
from UI.model.assembly_boolean import prepare_stock, verified_stock
from UI.model.assembly_transfer import split_edit
from UI.model.display_splice import assembled_mesh
from UI.model.display_patch import build_patch
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_exchange import assembly_labels, read_mesh, read_part, write_mesh, write_part
from UI.model.geometry_references import make_reference, GeometryReferenceBatch, preview_references
from UI.model.solid_operations import _solid_result, checked_step_body, import_step_body


class Stock:
    def __init__(self, part, graph, mesh, *, validated=False, transferred=False):
        self.part = part
        self.graph = graph
        self.mesh = mesh
        self.faces = None
        self.references = None
        self.validated = validated
        self.transferred = transferred
        self.previews = {}

    def preview_key(self, task):
        # A drag often crosses the same grid divisions in both directions.
        # Reuse only a complete request on this exact worker stock. A profile
        # supplied in a separate file is not described by the JSON packet.
        if (self.validated and task['kind'] == 'extrude' and task.get('reuse') and task.get('patch')
                and task.get('picks') and 'profile_count' not in task and not task.get('changes')
                and len(task['args']) > 1 and task['args'][1] in ('join', 'new_body')):
            return json.dumps(dict(task, reuse='stock'), sort_keys=True, allow_nan=False)
        return None

    def profiles(self, picks):
        if self.faces is None:
            self.faces = self.part.entities('Face')
        return [dict(temporary=True, face_index=index, pick_point=anchor,
                     face=cad.Face(TopoDS.Face_s(self.faces[index]))) for index, anchor in picks]


class _ExtrusionSource(ExtrusionBuilder):
    """Share the dialog's feature builders without retaining a renderer."""
    active_component_occurrence = None

    def __init__(self, stock):
        self.stock = stock
        self.current_part = stock.part
        self.parametric_graph = stock.graph

    def operation_geometry_selection(self, kind, index, *, anchor=None):
        stock = self.stock
        if stock.references is None:
            stock.references = GeometryReferenceBatch(stock.part)
        base = self.profile_operation_base()
        reference = make_reference(base, stock.part, kind, index, stock.graph.body_names.get(base),
                                   anchor=anchor, _lookup=stock.references)
        return dict(kind=kind, reference=reference)


def _extrude(stock, task, folder):
    source = _ExtrusionSource(stock)
    if 'sketch_picks' in task:
        source.profiles = []
        for key, index, anchor in task['sketch_picks']:
            sketch = stock.graph.results[key]
            face = sketch if isinstance(sketch, cad.Face) else sketch.profiles[index]
            source.profiles.append(dict(face=face, sketch_id=key, profile_index=index, pick_point=anchor))
    elif 'profile_count' in task:
        source.profiles = [dict(face=read_part(folder / f'profile-{i}.bin'))
                           for i in range(task['profile_count'])]
        source.active_normal = np.asarray(task['normal'])
    else:
        source.profiles = stock.profiles(task['picks'])
    args = (tuple(range(len(source.profiles))), *task['args'])
    options = dict(task['options'])
    graph = stock.graph
    scope = task.get('scope')
    if graph is None:
        return source.build_extrusion(*args, **options), None
    if indices := options.pop('affected_face_indices', None):
        options['affected'] = [source.operation_geometry_selection('face', index) for index in indices]
    if scope:
        operation, mode, names = scope
        field = f'extrude_{operation}_targets'
        options[field] = dict(mode=mode, bodies=list(names))
    feature = source.extrusion_feature(*args, **options)
    if 'edit' in task:
        # Preserve the timeline identity and hence the generated body names.
        identity, name = task['edit']
        feature = Feature(identity, name, feature.kind, feature.parameters, feature.input_id)
    token = preview_references.set(stock.references)
    try:
        candidate = graph.inserting(len(graph.features), [feature])
    finally:
        preview_references.reset(token)
    if candidate.latest_solid_id != feature.id:
        raise ValueError('The selected profile could not be extruded.')
    if scope and mode == 'auto':
        candidate = candidate.reviewed_extrusion_scope(feature, field)
    return candidate.latest_solid, candidate


def _step(stock, task):
    path = task['path']
    if task['kind'] == 'stream':
        # The isolated STEPControl reader must not resolve XCAF file links.
        from UI.model.fusion_geometry import _solid
        graph = _solid(Path(path))
        return graph.latest_solid, graph
    if stock.graph is None:
        return import_step_body(path, stock.part), None
    from UI.model.legacy_conversion import encode_body
    base = stock.graph
    feature = Feature.create(task['title'], 'frozen_body',
                             dict(brep=encode_body(import_step_body(path)), imported_project=True),
                             base.latest_solid_id)
    graph = base.inserting(len(base.features), [feature])
    return graph.latest_solid, graph


def edit_independent_prism(task, graph, mesh, cancel, preview):
    """Re-edit a simple New Body after the original worker has expired.

    Only the added prism needs a mesher. No Boolean, offset, target
    intersection, or replay of the assembly is allowed on this path.
    """
    from UI.model.display_patch import attach_patch, patch_source
    from UI.model.geometry_exchange import GeometryResult, finish_display
    from UI.model.ModelConverter import DisplayMesh

    args = task['args']
    if (len(graph.features) != 1 or graph.features[0].kind != 'frozen_body'
            or graph.features[0].input_id is not None
            or len(task.get('picks', ())) != 1 or task.get('changes')
            or tuple(args[1:]) != ('new_body', 0., 0., False, None, 'distance', None, False)
            or task['options'] not in ({}, {'expressions': {}})):
        return None
    stock = Stock(graph.latest_solid, graph, mesh)
    face = stock.profiles(task['picks'])[0]['face']
    if (face.geom_type != cad.GeomType.PLANE or face.wrapped.NbChildren() != 1
            or len(face.entities('Edge')) > 32
            or any(e.geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE) for e in face.edges())):
        return None
    previous = patch_source(stock.part, mesh)
    if previous is None or cancel.is_set():
        return None
    # Decoding the evaluated frozen root runs _read_shape's full BRepCheck.
    # The unchanged solids are never given to a fuse.
    token = verified_stock.set(stock.part)
    try:
        part, candidate = _extrude(stock, task, None)
    finally:
        verified_stock.reset(token)
    if cancel.is_set() or not (patch := build_patch(stock.part, part)):
        return None
    info, delta = patch
    del delta.field_data[CAD_SOURCE]
    if preview is not None:
        preview(delta.copy(deep=False))
    display = DisplayMesh.transferred(part, attach_patch(part, previous, info, delta))
    display.changed_mesh = delta
    if finish_display(display, cancel=cancel):
        return GeometryResult(part, candidate, display, ())
    return None


def _changes(folder, part, source):
    changes = []
    try:
        for name, shape, color in [('operation_added', part.cut(source), '#43cbb7'),
                                   ('operation_removed', source.cut(part), '#ef7d78')]:
            solid = _solid_result(shape)
            if solid is not None and solid.solids():
                write_mesh(folder / (name + '.mesh'), b123d_to_pro_mesh(solid, .02, .15))
                changes.append((name, color))
    except (ValueError, RuntimeError):
        return []
    return changes


class Session:
    def __init__(self):
        self.stock = self.candidate = None
        self.last_import = None

    def _display(self, part, previous, native_path):
        # STEP can reference other files. Always import and validate again,
        # and key only on the exact, ordered B-rep produced by the reader.
        if native_path is None:
            return assembled_mesh(part, previous)
        with native_path.open('rb') as stream:
            key = hashlib.file_digest(stream, 'sha256').digest()
        if self.last_import and self.last_import[0] == key:
            mesh = self.last_import[1].copy(deep=False)
            mesh.field_data[CAD_SOURCE] = np.array([id(part)], dtype=np.uint64)
            return mesh
        self.last_import = None
        mesh = assembled_mesh(part, previous)
        if mesh.GetActualMemorySize() <= 256 * 1024:  # VTK reports KiB
            self.last_import = key, mesh
        return mesh

    def run(self, folder, task, notify=None):
        if task.get('reuse') == 'candidate':
            self.stock = self.candidate
        elif task.get('reuse') != 'stock':
            graph = FeatureGraph.from_data(task['graph']) if 'graph' in task else None
            part = graph.latest_solid if graph is not None else (
                read_part(folder / 'input.bin') if task['has_part'] else None)
            mesh = read_mesh(folder / 'input.mesh', part) if task['mesh'] else None
            self.stock = Stock(part, graph, mesh)
        stock = self.stock
        self.candidate = None
        staged = (task['kind'] == 'step' and stock.part is None and stock.graph is None
                  and task.get('staged_source'))
        key = stock.preview_key(task)
        cached = stock.previews.get(key)
        patch = None
        if cached is not None:
            part, graph, patch = cached
        elif task['kind'] == 'extrude':
            token = verified_stock.set(stock.part if stock.validated else None)
            try:
                part, graph = _extrude(stock, task, folder)
            finally:
                verified_stock.reset(token)
        elif task['kind'] == 'history_stock':
            part, graph = stock.part if stock.validated else checked_step_body(stock.part), None
        elif staged:
            part = checked_step_body(read_part(folder / 'result.bin'))
            graph = None
        elif task['kind'] == 'stream' and task.get('staged_stream') and stock.part is None and stock.graph is None:
            from UI.model.fusion_geometry import verified_import_graph
            from UI.model.shared_step_import import load_staged_stream
            brep, count = load_staged_stream(folder / 'stream.bin')
            graph = verified_import_graph('Import STEP', brep, count)
            part = graph.latest_solid
        else:
            part, graph = _step(stock, task)
        if (folder / 'cancel').exists():
            return {}
        info = {}
        if graph is not None:
            feature = graph.features[-1]
            info.update(feature=vars(feature), names=graph.body_names[feature.id],
                        parent=stock.graph.latest_solid_id if stock.graph is not None else None)
            if feature.id in graph.reviewed_touched:
                info['touched'] = graph.reviewed_touched[feature.id]
        elif task['kind'] == 'step' and stock.part is None:
            info['labels'] = (json.loads((folder / 'labels.json').read_bytes()) if staged
                              else assembly_labels(part))
        if not staged:
            packet = None
            if stock.transferred and task.get('part_delta') and task['kind'] == 'extrude':
                packet = split_edit(stock.part, part)
            if packet:
                delta, layout = packet
                (folder / 'assembly.json').write_text(json.dumps(layout), encoding='utf-8')
                write_part(folder / 'result.bin', delta)
            else:
                write_part(folder / 'result.bin', part)
        if notify is not None:
            notify()
        previous = (stock.part, stock.mesh) if stock.mesh is not None else None
        standalone = task['kind'] in ('step', 'stream') and stock.part is None
        if cached is None and task.get('patch') and task.get('reuse') and task['kind'] == 'extrude':
            try:
                patch = build_patch(stock.part, part, reuse_faces=stock.validated and stock.mesh is not None)
            except (ValueError, KeyError, RuntimeError, TypeError, IndexError, AttributeError):
                pass  # A noncanonical mesh needs a complete conversion.
        if patch is not None:
            info['patch'], mesh = patch
        else:
            mesh = self._display(part, previous, folder / 'result.bin' if standalone else None)
        if (folder / 'cancel').exists():
            return {}
        if task.get('changes'):
            info['changes'] = _changes(folder, part, stock.part)
        write_mesh(folder / 'result.mesh', mesh)
        if (key is not None and patch is not None and mesh.GetActualMemorySize() <= 8192
                and len(info['patch']['ids']) <= 512):
            # Keep at most three small deltas, never a second full display.
            stock.previews.pop(key, None)
            if len(stock.previews) >= 3:
                del stock.previews[next(iter(stock.previews))]
            stock.previews[key] = part, graph, patch
        if task['kind'] == 'history_stock':
            # The next preview reuses the source graph, not the graphless
            # display packet just returned to the timeline.
            stock.mesh = mesh
            stock.validated = True
            return info
        # A patch is never the complete display of this stock. On the next
        # operation the viewport can supply its new canonical mesh again.
        self.candidate = Stock(part, graph, None if patch else mesh,
                               validated=task['kind'] in ('step', 'stream'), transferred=True)
        return info


def serve():
    session = Session()
    for line in sys.stdin.buffer:
        folder = Path(json.loads(line))
        try:
            task = json.loads((folder / 'request.json').read_bytes())
            response = session.run(folder, task, lambda: print('FLUENTCAD_PART', flush=True))
            data = json.dumps(response, allow_nan=False)
        except Exception as exc:
            data = json.dumps({'error': str(exc) or 'Geometry calculation failed.'})
            # Never reuse a partially evaluated or cancelled native operation.
            session = Session()
        (folder / 'response.json').write_text(data, encoding='utf-8')
        print('FLUENTCAD_DONE', flush=True)
        # This process is idle while the viewport installs the first frame.
        # Never prime a tool, its contacts, or a proposed edit here.
        stock = session.candidate
        if stock is not None and stock.validated and stock.part is not None:
            prepare_stock(stock.part)
            if stock.graph is not None and isinstance(stock.part, cad.Compound) and stock.part.wrapped.NbChildren() >= 8:
                try:
                    references = GeometryReferenceBatch(stock.part)
                    stock.faces = getattr(references.entities('face'), 'shapes', None)
                    stock.references = references
                except (ValueError, TypeError, RuntimeError, IndexError, AttributeError):
                    pass  # An optional cache must not bring down the worker.

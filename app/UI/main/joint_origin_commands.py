"""Create reusable exact Joint Origins from preselected solid geometry."""

import numpy as np
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature
from UI.model.joint_origin import (JOINT_BETWEEN_FACES, JOINT_EDGE_INTERSECTION, JOINT_ORIGIN, JOINT_PLANE_METHOD,
                                   live_joint_frame, prepare_joint_between_faces, prepare_joint_edge_intersection,
                                   prepare_joint_origin)


def create_joint_origin(owner):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or manager.current_part is None:
        owner.report_status('Select one vertex on an active parametric solid.')
        return False
    if graph.latest_solid is not manager.current_part or len(manager.selected_vertices) != 1:
        owner.report_status('Select exactly one solid vertex first.')
        return False
    try:
        point, = manager.selected_vertices
        indices = [index for index, vertex in enumerate(graph.latest_solid.vertices())
                   if np.linalg.norm(np.asarray(tuple(vertex.center())) - point) <= 1.e-7]
        if len(indices) != 1:
            raise ValueError('The selected vertex is shared or ambiguous.')
        source, args = prepare_joint_origin(graph, indices[0])
        title, ok = owner.panel_inputs.getText(owner.window, 'Joint Origin (Root XYZ)', 'Name', text='Joint Origin')
        if not ok or graph is not manager.parametric_graph:
            return False
        title = title.strip()
        if not 1 <= len(title) <= 80 or not title.isprintable():
            raise ValueError('Enter a printable Joint Origin name up to 80 characters.')
        return _install(owner, graph, Feature.create(title, JOINT_ORIGIN, args, source))
    except (ValueError, RuntimeError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, 'Joint Origin', str(exc))
        return False


def create_joint_between_faces(owner):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or manager.current_part is None:
        owner.report_status('Select two opposing planar faces on an active parametric solid.')
        return False
    if graph.latest_solid is not manager.current_part or len(manager.selected_face_ids) != 2:
        owner.report_status('Ctrl-click two opposing planar faces first.')
        return False
    primary = manager.selected_face_id
    indices = sorted(manager.selected_face_ids, key=lambda index: (index != primary, index))
    try:
        source, args = prepare_joint_between_faces(graph, indices)
        title, ok = owner.panel_inputs.getText(owner.window, 'Joint Origin Between Faces',
                                               'Name (Z follows the primary face)', text='Joint Origin Between Faces')
        if not ok or graph is not manager.parametric_graph:
            return False
        title = title.strip()
        if not 1 <= len(title) <= 80 or not title.isprintable():
            raise ValueError('Enter a printable Joint Origin name up to 80 characters.')
        return _install(owner, graph, Feature.create(title, JOINT_BETWEEN_FACES, args, source))
    except (ValueError, RuntimeError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, 'Joint Origin Between Faces', str(exc))
        return False


def create_joint_edge_intersection(owner):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or manager.current_part is None:
        owner.report_status('Select two intersecting straight edges on an active parametric solid.')
        return False
    if graph.latest_solid is not manager.current_part or len(manager.selected_edge_indices) != 2:
        owner.report_status('Ctrl-click two intersecting straight edges first.')
        return False
    label = 'Joint Origin at Edge Intersection'
    try:
        source, args = prepare_joint_edge_intersection(graph, sorted(manager.selected_edge_indices))
        title, ok = owner.panel_inputs.getText(owner.window, label, 'Name (Root XYZ)', text=label)
        if not ok or graph is not manager.parametric_graph:
            return False
        title = title.strip()
        if not 1 <= len(title) <= 80 or not title.isprintable():
            raise ValueError('Enter a printable Joint Origin name up to 80 characters.')
        return _install(owner, graph, Feature.create(title, JOINT_EDGE_INTERSECTION, args, source))
    except (ValueError, RuntimeError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, label, str(exc))
        return False


def joint_origin_plane(owner, feature_id):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or live_joint_frame(graph, feature_id) is None:
        owner.report_status('Select a Joint Origin still attached to its original geometry and occurrence.')
        return False
    try:
        feature = Feature.create('Plane from Joint Origin', 'datum_plane',
                                 {'method': JOINT_PLANE_METHOD, 'origin_id': feature_id}, graph.latest_solid_id)
        return _install(owner, graph, feature)
    except (ValueError, RuntimeError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, 'Plane from Joint Origin', str(exc))
        return False


def _install(owner, graph, feature):
    candidate = graph.inserting(len(graph.features), (feature,))
    if feature.id not in candidate.results:
        raise ValueError(candidate.blocked.get(feature.id, 'The Joint Origin is unavailable.'))
    manager = owner.action_manager
    manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
    manager.set_datum_plane_visible(feature.id, True)
    manager.timeline_callback()
    return True

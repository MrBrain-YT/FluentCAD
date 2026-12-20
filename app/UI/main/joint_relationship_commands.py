"""Relationship Browser actions reuse the native Timeline joint commands."""

from UI.model.component_graph import ASSEMBLY_JOINT_KINDS, MOTION_JOINT_KINDS, RIGID_JOINT_KIND
from UI.model.joint_relationships import describe_joint_relationships


def run_joint_relationship_command(owner, command, identity):
    manager = owner.action_manager
    graph = manager.parametric_graph
    feature = graph.feature_step(identity) if graph is not None else None
    if (feature is None or feature.kind not in ASSEMBLY_JOINT_KINDS or not owner._direct_model_allowed()):
        return False
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    if command == 'joint_timeline':
        return owner.reveal_timeline_feature(identity)
    if command == 'joint_select':
        row = describe_joint_relationships(graph).get(identity)
        if row is None or not row.bodies or graph.latest_solid is not manager.current_part:
            owner.report_status(tr('The joint participants are not available in the current model.'))
            return False
        owner.model_browser.clearSelection()
        changed = manager.project_selection.select([('body', index) for index in row.bodies])
        owner.model_browser.sync_scene_selection()
        return changed
    if manager.active_component_occurrence is not None:
        return False
    try:
        if command == 'joint_suppress':
            return owner.apply_timeline_suppression(graph, {identity}, not feature.suppressed)
        if feature.id not in graph.results:
            return False
        if command == 'joint_animate' and feature.kind in MOTION_JOINT_KINDS:
            return owner.animate_revolute_joint(identity)
        if command == 'joint_contact_drive' and feature.kind == 'slider_joint_axis':
            from UI.main.slider_contact_drive import open_slider_contact_drive

            return open_slider_contact_drive(owner, identity)
        if command == 'joint_edit' and (feature.kind in MOTION_JOINT_KINDS or feature.kind == RIGID_JOINT_KIND):
            return owner.edit_feature_settings(feature)
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
    return False

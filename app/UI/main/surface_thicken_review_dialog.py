"""Review thickness on several surface bodies and confirm one native group."""
from PySide6 import QtWidgets

from UI.main.surface_offset_review_dialog import OffsetReviewDialog, SurfaceReviewsOverlay
from UI.model.surface_thicken_review import build_thicken_review, thicken_sources

THICKEN_PREVIEW_PREFIX = 'reviewed-surface-thicken'


class ThickenReviewDialog(OffsetReviewDialog):
    title = 'Thicken Multiple Surfaces'
    instructions = ('Review separate solid walls together. No source is consumed, and the solids are not joined. '
                    'Use the individual Thicken command to cut stock.')
    dimension = 'Thickness'
    mode_label = 'Thickness mode'
    common_mode = 'Shared thickness'
    individual_mode = 'Thickness per surface'
    reviewed = '{count} independent solid wall(s) ready.'
    initial = '1'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.direction = QtWidgets.QComboBox()
        self.direction.addItem(self.translate('One Side (signed)'), False)
        self.direction.addItem(self.translate('Symmetric total'), True)
        self.form.insertRow(0, self.translate('Direction'), self.direction)
        self.direction.currentIndexChanged.connect(self._invalidate)

    def _build_args(self, values):
        return bool(self.direction.currentData()), values


def open_thicken_review(owner, *, surface_ids):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    translate = getattr(getattr(owner, 'shell_language', None), 'text', str)
    if manager.active_component_occurrence is not None:
        owner.report_status(owner._component_context_notice())
        return False
    graph = manager.parametric_graph
    if graph is None or graph.latest_solid is not manager.current_part:
        owner.report_status(translate('Thicken requires a parametric surface body.'))
        return False
    try:
        plans = thicken_sources(graph, surface_ids)
    except (ValueError, RuntimeError) as error:
        owner.report_status(translate(str(error)))
        return False

    from UI.model.ModelConverter import b123d_to_pro_mesh

    current = owner._model_edit_baseline(manager, graph)
    overlay = SurfaceReviewsOverlay(owner.plotter, current, b123d_to_pro_mesh, prefix=THICKEN_PREVIEW_PREFIX)
    names = tuple(f"{translate('Thicken Surface')} · {item.label}" for item in plans)

    def candidate(options):
        if not current():
            raise ValueError('The model changed while editing the surface.')
        symmetric, values = options
        return build_thicken_review(graph, plans, values, names, symmetric)

    dialog = ThickenReviewDialog(plans, manager.document_units, candidate, overlay.preview,
                                 lambda index: overlay.highlight(plans[index] if index is not None else None),
                                 owner.window, current=current, translate=translate)
    try:
        if owner.exec_viewport_tool(dialog) != QtWidgets.QDialog.DialogCode.Accepted or dialog.candidate is None:
            return False
        if not current() or not owner._direct_model_allowed():
            owner.report_status(translate('The model changed while editing the surface.'))
            return False
        if manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True) is False:
            return False
    finally:
        overlay.close()
        dialog.deleteLater()
    owner.report_status(translate('Separate solid walls created. The source geometry was kept.'))
    return True

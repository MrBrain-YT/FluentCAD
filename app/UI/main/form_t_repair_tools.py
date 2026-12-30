"""Review, repair and finish the active T-spline editor transaction."""
from copy import deepcopy
from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from UI.main.form_t_mesh_editor import selected_anchors, split_face, subdivision_lines
from UI.main.form_t_mesh_editor_input import TMeshInput
from UI.model.document_units import LENGTH_UNITS
from UI.model.form_plane_t_mesh import FORM_PLANE_T_MESH as MESH
from UI.model.form_t_repair import diagnose_t_mesh, line_draft, move_draft, repair_t_mesh
from UI.model.form_t_repair_output import finish_t_mesh


_RU = {
    'Body from {name}': 'Тело из «{name}»',
    'Insert a partial T-mesh line first.': 'Сначала вставьте частичную линию T-сетки.',
    'The requested T-mesh already passes these checks.': 'Эта T-сетка уже прошла выбранные проверки.',
    'This knot interval is already covered.': 'Этот участок уже покрыт узловой линией.',
    'No nonzero repair preserves the T-mesh and its dependent features.':
        'Не удалось сохранить часть правки и пересчитать зависимые операции.',
    'No original anchor movement can be repaired.': 'Нет смещений исходных узлов для исправления.',
    'The base cage cannot support this thickness. Reduce the thickness.':
        'Исходная сетка не допускает такую толщину. Уменьшите толщину.',
    'Restore the suppressed linked surface first.': 'Сначала восстановите подавленную связанную поверхность.',
    'Enter a signed thickness over 0.0004 mm in magnitude or a positive symmetric total.':
        'Модуль толщины должен превышать 0,0004 мм. Для симметрии введите положительную общую толщину.',
    'The thickness exceeds the certified nonintersecting normal-segment distance.':
        'Для такой толщины нельзя исключить пересечение нормалей.',
    'Choose an independent rectangular bicubic T-mesh.': 'Выберите независимую прямоугольную бикубическую T-сетку.',
}


def _pending_edit(panel, args, action, scale, drag_delta=None):
    """Reconstruct only the failed action while the editor still holds its inputs."""
    if action == 'move':
        keys = selected_anchors(panel.selection)
        if drag_delta is not None:
            return move_draft(args, keys, drag_delta)
        return move_draft(args, keys, [spin.value() * scale for spin in panel.vectors],
                          axis=panel.rotation.currentData(), degrees=panel.angle.value(), factor=panel.factor.value())
    if action == 'subdivide':
        draft = deepcopy(args)
        spec = draft.setdefault(MESH, {'offsets_xyz': []})
        spec['segments'] = subdivision_lines(args, panel.preview.chart, panel.selection)
        return draft
    if action == 'split':
        line = split_face(panel.preview.chart, panel.selection[0], panel.axis.currentData())
    else:
        line = panel.line()
    if action == 'update':
        args = deepcopy(args)
        args[MESH]['segments'].pop(panel.segment.currentData())
    return line_draft(args, line['axis'], line['at'], line['from'], line['to'])


def attach_t_mesh_tools(*, layout, dialog, tr, get_state, verify, approve, current, scale):
    """Add tools without installing a graph or owning an independent undo stack."""
    russian = getattr(getattr(tr, '__self__', None), 'locale', '') == 'Russian'

    def translate(en, ru=None):
        return (ru or _RU.get(en) or tr(en)) if russian else tr(en)

    pointer = dialog.findChild(TMeshInput)
    panel = pointer.panel if pointer else None
    tabs = dialog.findChild(QtWidgets.QTabWidget, 'tMeshTabs')
    if tabs is not None:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QFormLayout(page)
        layout.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
        tabs.addTab(page, translate('Check and repair', 'Проверка'))

    def button(name, en, ru):
        item = QtWidgets.QPushButton(translate(en, ru))
        item.setObjectName(name)
        item.setAutoDefault(False)
        layout.addRow(item)
        return item

    def label():
        item = QtWidgets.QLabel()
        item.setTextFormat(QtCore.Qt.PlainText)
        item.setWordWrap(True)
        layout.addRow(item)
        return item

    label().setText(translate(
        'Finish Form saves a linked surface. Enter a thickness to check a normal offset and create a separate body.',
        '«Завершить форму» сохраняет связанную поверхность. Для отдельного тела задайте толщину по нормали.'))
    unit = next((name for name, value in LENGTH_UNITS.items() if value == scale), '')
    width = QtWidgets.QDoubleSpinBox()
    width.setObjectName('tMeshThickness')
    width.setDecimals(8)
    width.setRange(-1.e6 / scale, 2.e6 / scale)
    width.setSingleStep(.1 / scale)
    width.setSuffix(' ' + unit)
    layout.addRow(translate('Signed thickness', 'Толщина со знаком'), width)
    symmetric = QtWidgets.QCheckBox(translate('Symmetric total thickness', 'Симметрично, общая толщина'))
    symmetric.setObjectName('tMeshSymmetric')
    layout.addRow(symmetric)
    check = button('diagnoseTMesh', 'Check T-mesh', 'Проверить T-сетку')
    repair = button('repairTMesh', 'Preview repair', 'Показать исправление')
    repair.setToolTip(translate(
        'Shorten a rejected move or extend and merge knot lines. To fit a wall, reduce existing T-anchor offsets.',
        'Уменьшить отклонённое смещение или продлить и объединить линии. Для утолщения уменьшить смещения узлов.'))
    detail = label()
    detail.setObjectName('tMeshDiagnostics')
    body = button('finishTMeshBody', 'Create new body', 'Создать новое тело')
    body.setEnabled(False)
    pending = None

    def clear_report(*_):
        detail.clear()
        body.setEnabled(pending is None and bool(width.value()) and (not symmetric.isChecked() or width.value() > 0.))

    def reset(*_):
        nonlocal pending
        pending = None
        clear_report()

    def require_current():
        if not current() or pointer is not None and pointer.press is not None:
            raise ValueError('The model changed while editing the surface.')

    def state():
        require_current()
        graph, step, args, candidate = get_state()
        if candidate is not None and candidate.feature_step(step.id) != replace(step, parameters=args):
            raise ValueError('The model changed while editing the surface.')
        failed = panel is not None and not panel.keep.isHidden()
        if failed:
            if pending is None or pending[0] != args:
                raise ValueError(translate('Keep the last verified shape before continuing.',
                                           'Для продолжения оставьте последнюю проверенную форму.'))
            if candidate is None:
                candidate = graph.replacing(replace(step, parameters=args))
            return candidate, step.id, pending[1]
        if candidate is None:
            if args != step.parameters:
                return graph, step.id, args
            raise ValueError('The model changed while editing the surface.')
        return candidate, step.id, None

    def options():
        return dict(thickness=width.value() * scale or None, symmetric=symmetric.isChecked())

    def report():
        graph, identity, draft = state()
        result = diagnose_t_mesh(graph, identity, draft, **options())
        lines = []
        if result.endpoint_corrections and russian:
            for item in result.endpoint_corrections:
                lines.append(f'{item.axis.upper()} @ {item.station:.10g} · '
                             f'округлённый конец {item.requested:.16g} → узел {item.knot:.16g}')
        elif result.message:
            lines.append(translate(result.message))
        if result.chart is not None:
            mesh = result.chart.t_mesh
            if result.chart.holes:
                lines.append(translate('Cutouts ', 'Вырезов ') + str(len(result.chart.holes)))
            lines.append(translate(
                '{n} anchors · {t} T-junctions · {c} cells',
                'Узлов {n} · Т-соединений {t} · ячеек {c}').format(
                    n=mesh.authored_count, t=len(mesh.junctions), c=len(mesh.cells)))
            lines.append(translate('Rank margin {r:.4g} · unity error {e:.3g}',
                                   'Запас ранга {r:.4g} · ошибка разбиения единицы {e:.3g}').format(
                                       r=mesh.rank_margin, e=mesh.partition_error))
        if result.bound is not None:
            lines.append(translate('Projection bound {b:.5g} / 0.85',
                                   'Оценка проекции {b:.5g} / 0,85').format(b=result.bound))
        if result.anchors:
            lines.append(translate('Affected anchors ', 'Узлы в зоне риска ') +
                         ', '.join(map(str, result.anchors[:8])) + (' …' if len(result.anchors) > 8 else ''))
        if result.code == 'topology' and draft is not None:
            old = graph.feature_step(identity).parameters.get(MESH, {}).get('segments', [])
            for line in draft[MESH]['segments']:
                if line not in old:
                    lines.append(f"{line['axis'].upper()} @ {line['at']:.6g} · {line['from']:.6g}–{line['to']:.6g}")
        if result.tube_distance is not None:
            lines.append(translate('Normal distance limit ', 'Предел расстояния по нормали ') +
                         f'{result.tube_distance / scale:.6g} {unit}')
        if result.passed:
            lines.append(translate('Surface and dependencies checked.', 'Поверхность и зависимости проверены.'))
        detail.setText('\n'.join(lines))

    def preview():
        graph, identity, draft = state()
        if draft is not None and pending[2] == 'subdivide':
            from UI.model.form_t_subdivide import repair_subdivision
            proposal, extended = repair_subdivision(graph, identity, draft[MESH]['segments'])
            require_current()
            verify(proposal)
            reset()
            detail.setText(translate('Extended knot line ', 'Продлена узловая линия ') +
                           f"{extended['axis'].upper()} @ {extended['at'] * 100:.6g}% · "
                           f"{extended['from'] * 100:.6g}–{extended['to'] * 100:.6g}%")
            return
        # A failed edit takes precedence over optional settings for a future wall.
        fixed = repair_t_mesh(graph, identity, draft, **(options() if draft is None else {}))
        require_current()
        selection = panel.selection if panel and fixed.fraction is not None else None
        verify(fixed.proposal, selection)
        reset()
        if fixed.fraction is None:
            message = translate('Knot lines repaired and checked.', 'Узловые линии исправлены и проверены.')
        else:
            message = translate('Kept {f:.5g}% of the displacement of {n} anchors.',
                                'Сохранено {f:.5g}% смещения. Изменено узлов {n}.').format(
                                    f=fixed.fraction * 100., n=len(fixed.anchors))
        detail.setText(message)

    def finish():
        graph, identity, draft = state()
        if draft is not None or not width.value():
            raise ValueError(translate('Repair the edit and enter a nonzero thickness.',
                                       'Исправьте правку и задайте ненулевую толщину.'))
        built = finish_t_mesh(graph, identity, **options(), tr=translate)
        require_current()
        if get_state()[3] is not graph:
            raise ValueError('The model changed while editing the surface.')
        approve(built)

    def run(action):
        try:
            action()
        except (ValueError, RuntimeError) as error:
            detail.setText(translate(str(error)))

    def capture(action, delta=None):
        nonlocal pending
        reset()
        if not current() or panel.keep.isHidden():
            return
        body.setEnabled(False)
        _, _, args, _ = get_state()
        # The host leaves the checked recipe intact on failure. Preserve
        # that baseline and the failed target until Keep / Undo / Repair.
        draft = _pending_edit(panel, args, action, scale, delta)
        pending = args, draft, action
        report()

    width.valueChanged.connect(clear_report)
    symmetric.toggled.connect(clear_report)
    check.clicked.connect(lambda: run(report))
    repair.clicked.connect(lambda: run(preview))
    body.clicked.connect(lambda: run(finish))
    if panel is not None:
        for action in ('move', 'insert', 'split', 'update', 'subdivide'):
            getattr(panel, action).clicked.connect(lambda _=False, action=action: run(lambda: capture(action)))
        for item in (panel.keep, panel.undo, panel.redo, panel.remove, panel.batch,
                     panel.cut, panel.contours):
            item.clicked.connect(reset)
        # A released drag has no spin-box value. Retain its exact local XYZ
        # vector only if the existing drag handler rejects the release.
        drag = pointer.on_drag

        def capture_drag(delta, release):
            drag(delta, release)
            if release:
                run(lambda: capture('move', delta))

        pointer.on_drag = capture_drag

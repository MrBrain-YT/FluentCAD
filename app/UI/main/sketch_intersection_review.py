"""Small inspection list for the spatial section preview, docked below ViewCube."""

from PySide6 import QtCore, QtWidgets

from UI.main.section_review_table import SectionReviewTable
from UI.model.sketch_surface_projection_session import ordered_opening_roles


_SIDE_LABELS = {
    'start': 'Start side boundary', 'end': 'End side boundary',
}
_END_LABELS = {
    'bottom': 'Lower boundary', 'top': 'Upper boundary',
}
_CLAMP_LABELS = {
    'clamped-start': 'Clamped to start side',
    'clamped-end': 'Clamped to end side',
    'clamped-both': 'Clamped to both sides',
    'minor-clamped-start': 'Clamped to the first torus rim',
    'minor-clamped-end': 'Clamped to the last torus rim',
    'minor-clamped-both': 'Clamped to both torus rims',
    'latitude-clamped-start': 'Clamped to the lower latitude rim',
    'latitude-clamped-end': 'Clamped to the upper latitude rim',
    'latitude-clamped-both': 'Clamped to both latitude rims',
    'outer-minor-start': 'Outer ring, start rim',
    'outer-minor-end': 'Outer ring, end rim',
    'inner-minor-start': 'Inner ring, start rim',
    'inner-minor-end': 'Inner ring, end rim',
    'outer': 'Outer toroidal ring',
    'inner': 'Inner toroidal ring',
    'cylinder-azimuth-start': 'Start angular side of cylinder',
    'cylinder-azimuth-end': 'End angular side of cylinder',
    'cylinder-spatial-rail': 'Spatial spline on cylinder',
    'cylinder-upper-rim': 'Upper cylinder rim',
    'cylinder-lower-rim': 'Lower cylinder rim',
    'upper-spherical-rim': 'Upper spherical rim',
    'lower-spherical-rim': 'Lower spherical rim',
}
_TYPE_LABELS = {
    'LINE': 'Line', 'CIRCLE': 'Circular arc', 'ELLIPSE': 'Ellipse', 'BEZIER': 'Bézier curve', 'BSPLINE': 'Spline',
}


_AXIAL_RIM_LABELS = {
    'rim-lower': 'Original lower cylinder rim',
    'rim-upper': 'Original upper cylinder rim',
}


def _piece_labels(translate, index, piece, openings):
    if piece.axial_rim:
        where = translate(_AXIAL_RIM_LABELS[piece.axial_rim])
    elif piece.role in openings:
        where = translate('Elliptical opening {index}' if piece.native_type == 'ELLIPSE' else 'Circular opening {index}').format(
            index=openings[piece.role])
    elif piece.role == 'outer':
        where = translate('Outer circular boundary')
    elif piece.role == 'ellipse_outer':
        where = translate('Outer elliptical boundary')
    elif piece.role == 'polygon':
        where = translate('Straight boundary')
    elif piece.role == 'projected':
        where = translate('Projected source curve')
    elif piece.role in _CLAMP_LABELS:
        where = translate(_CLAMP_LABELS[piece.role])
    else:
        side, _, end = piece.role.partition('-')
        restrictions = [translate(label) for label in (_SIDE_LABELS.get(side), _END_LABELS.get(end)) if label]
        where = ' / '.join(restrictions) if restrictions else translate('Face interior')
    native = translate(_TYPE_LABELS.get(piece.native_type, piece.native_type))
    detail = translate('Piece {index}: {type} · {where}').format(index=index, type=native, where=where)
    if piece.ring and piece.ring != piece.role and piece.ring in _CLAMP_LABELS:
        detail += ' · ' + translate(_CLAMP_LABELS[piece.ring])
    # The opening identity is needed for choosing a rim, before the edge
    # type or piece number. Keep it visible when the dock elides a row.
    if piece.role in openings:
        if piece.source_end in ('start', 'end'):
            caption = translate('Circular opening {opening} · Spline start' if piece.source_end == 'start'
                                else 'Circular opening {opening} · Spline end').format(opening=openings[piece.role])
            return caption, f'{caption} · {detail}'
        short = translate('Elliptical opening {opening} · Piece {index}' if piece.native_type == 'ELLIPSE' else
                          'Circular opening {opening} · Piece {index}').format(opening=openings[piece.role],index=index)
        return short, detail
    if piece.axial_rim or piece.role in ('outer','ellipse_outer') or piece.role in _CLAMP_LABELS:
        short = translate('{where} · Piece {index}').format(where=where, index=index)
        return short, detail
    return detail, detail


def _reviewed_openings(rows):
    # The same arc can read as two pieces at an authored seam; identifiers
    # are face-local, so equivalent stations on different supports differ.
    keys = {(row.support, piece.role) for row in rows for piece in row.details
            if piece.role.startswith('opening:')}
    return len(keys)


def _has_circular_boundary(row):
    return any(piece.role in ('outer','ellipse_outer') or piece.role.startswith('opening:') for piece in row.details)


def _shows_boundary_by_default(row):
    return bool(row.axial_rims) or _has_circular_boundary(row) or (
        len(row.details) == 1 and (row.details[0].role in _SIDE_LABELS or row.details[0].role in _CLAMP_LABELS))


_SPLINE_OUTER_EDGES = ('U−','U+','V−','V+')


def _spline_endpoint_detail(translate,ends):
    descriptions=[]
    for witnesses in ends:
        pieces=[]
        for face,kind,slot,edge in witnesses:
            if kind=='outer' and slot==4:
                label=translate('Spline face {face}: outer chamfer edge').format(face=face+1)
            elif kind=='outer':
                template='Spline face {face}: outer side {side}'
                label=translate(template).format(face=face+1,side=_SPLINE_OUTER_EDGES[slot])
            else:
                template={'line':'Spline face {face}, opening {opening}: straight edge {edge}',
                          'circle':'Spline face {face}, opening {opening}: circular arc {edge}',
                          'ellipse':'Spline face {face}, opening {opening}: elliptical arc {edge}'}[kind]
                label=translate(template).format(face=face+1,opening=slot+1,edge=edge+1)
            pieces.append(label)
        descriptions.append(' + '.join(pieces))
    return translate('Start: {start} · End: {end}').format(start=descriptions[0],end=descriptions[1])


def _reversing_sketch_detail(translate, role):
    labels = {
        'driver-start': 'Start of first spline',
        'driver-end': 'End of first spline',
        'guide-start': 'Start of second spline',
        'guide-end': 'End of second spline',
    }

    def endpoint(token):
        name, _, suffix = token.partition(':')
        text = translate(labels[name])
        if suffix:
            rank, sign = suffix.split(':')
            text = translate('{boundary}, crossing {rank} ({sign})').format(
                boundary=text, rank=rank, sign='+' if sign == '+' else '−')
        return text

    crossings, separator, path = role.partition('|')
    first, last = crossings.split('>')
    detail = translate('Start: {start} · End: {end}').format(start=endpoint(first), end=endpoint(last))
    if separator:
        indices, _, count = path.partition('/')
        if '.' in count:
            cells = indices.split(',')
            pairs = ' → '.join(value.replace('.', ' / ') for value in cells)
            detail += ' · ' + translate('First / second spline spans: {pairs}').format(pairs=pairs)
            changes = [f'{a[0]} / {a[2]}' for a, b in zip(cells, cells[1:])
                       if a[0] != b[0] and a[2] != b[2]]
            if changes:
                detail += ' · ' + translate('Both splines change span together after {pairs}.').format(
                    pairs=', '.join(changes))
        else:
            detail += ' · ' + translate('First spline spans: {indices} of {count}').format(
                indices=', '.join(indices.split(',')), count=count)
    return detail


class SketchIntersectionReview(QtWidgets.QWidget):
    """Selecting a row only highlights the existing preview; it never edits a sketch."""

    def __init__(self, translate, parent=None, *, projected=False):
        super().__init__(parent)
        self.translate = translate
        self.setObjectName('sketchIntersectionReview')
        self.rows = SectionReviewTable(translate, projected=projected)

        self.base_note = translate('Choose a row to highlight a curve. Apply keeps every listed curve.')
        self.details_note = translate('Expand a path to highlight individual pieces. Apply keeps the whole path.')
        self.circle_note = translate('Circular openings used: {count}. Select a piece to highlight its edge.')
        self.outer_note = translate('Outer circular boundary used. Select a piece to highlight its edge.')
        self._idle_note = self.base_note
        self.note = QtWidgets.QLabel(self.base_note)
        self.note.setObjectName('sketchIntersectionSelectionDetail')
        self.note.setWordWrap(True)
        self.note.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.note.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Minimum)
        self.note.setTextFormat(QtCore.Qt.PlainText)
        self.clear = QtWidgets.QPushButton(translate('Show All Curves'))
        self.clear.clicked.connect(self.rows.clearSelection)
        self.clear.setEnabled(False)
        self.rows.itemSelectionChanged.connect(self._selection_changed)
        self.rows.setMouseTracking(True)
        self.rows.viewport().setMouseTracking(True)
        self.rows.viewport().installEventFilter(self)
        self.rows.itemEntered.connect(self._hover_item)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 3, 0, 0)
        # Keep the complete selected path above any scrolling curve list.
        layout.addWidget(self.note)
        layout.addWidget(self.rows)
        layout.addWidget(self.clear)
        self.session = None
        self._data = ()
        self.hide()

    def attach(self, session):
        self.session = session
        session.set_review_callback(self.set_rows)

    def set_rows(self, rows):
        rows = tuple(rows)
        if rows == self._data:
            return
        expansion = {item.data(0, QtCore.Qt.UserRole): item.isExpanded()
                     for i in range(self.rows.topLevelItemCount())
                     if (item := self.rows.topLevelItem(i)) is not None}
        self._data = rows
        details_visible = any(row.details for row in rows)
        with QtCore.QSignalBlocker(self.rows):
            self.rows.setRootIsDecorated(details_visible)
            self.rows.setItemsExpandable(details_visible)
            self.rows.clear()
            for row in rows:
                tr = self.translate
                reversing_role = (row.analytic_role or '').startswith('reversing-sketch/')
                if row.axial_rims:
                    label = tr('Cylinder path with original rims')
                elif reversing_role:
                    label = tr('Exact spline branch {index}').format(index=row.branch)
                elif row.analytic_role:
                    side, _, index = row.analytic_role.partition(':')
                    analytic_names = {
                        'negative': 'Negative-side rail {index}', 'positive': 'Positive-side rail {index}',
                        'lower': 'Lower circular section {index}', 'upper': 'Upper circular section {index}',
                        'single': 'Circular section {index}',
                        'meridian-negative': 'Meridian branch A, arc {index}',
                        'meridian-positive': 'Meridian branch B, arc {index}',
                        'difference': 'First elliptical branch, arc {index}',
                        'villarceau-negative': ('First complete inclined circle' if row.closed else 'First inclined circle, arc {index}'),
                        'torus-inner': ('Inner torus circle' if row.closed else 'Inner torus arc {index}'),
                        'torus-outer': ('Outer torus circle' if row.closed else 'Outer torus arc {index}'),
                        'tube-negative': ('Negative tube circle' if row.closed else 'Negative tube arc {index}'),
                        'tube-positive': ('Positive tube circle' if row.closed else 'Positive tube arc {index}'),
                        'cone-plane': ('Cone section ellipse' if row.closed else 'Cone section, elliptical arc {index}'),
                        'cylinder-plane': ('Cylinder section ellipse' if row.closed else 'Cylinder section, elliptical arc {index}'),
                        'revolution-plane': ('Exact revolution section circle' if row.closed else 'Exact revolution section arc {index}'),
                        'cylinder-sector-window/sector-start-to-bottom': 'Sector start side to lower window rim',
                        'cylinder-sector-window/sector-start-to-top': 'Sector start side to upper window rim',
                        'cylinder-sector-window/top-island': 'Middle arc at upper window rim',
                        'cylinder-sector-window/bottom-island': 'Middle arc at lower window rim',
                        'cylinder-sector-window/bottom-to-sector-end': 'Lower window rim to sector end side',
                        'cylinder-sector-window/top-to-sector-end': 'Upper window rim to sector end side',
                        'cylinder-window/top-island': 'Window ellipse, inner arc at the upper rim',
                        'cylinder-window/bottom-island': 'Window ellipse, inner arc at the lower rim',
                        'cylinder-window/top-around': 'Window ellipse, outer arc at the upper rim',
                        'cylinder-window/bottom-around': 'Window ellipse, outer arc at the lower rim',
                        'sphere-plane': ('Spherical section circle' if row.closed else 'Spherical section, arc {index}'),
                        'villarceau-positive': ('Second complete inclined circle' if row.closed else 'Second inclined circle, arc {index}'),
                        'parabola': 'Parabola arc {index}', 'hyperbola': 'Hyperbola arc {index}',
                        'sum': 'Second elliptical branch, arc {index}',
                    }
                    if row.plate_cut_end:
                        labels = {
                            ('start', True): 'Plate edge → lower window rim',
                            ('start', False): 'Plate edge → upper window rim',
                            ('end', True): 'Lower window rim → plate edge',
                            ('end', False): 'Upper window rim → plate edge',
                        }
                        label = tr(labels[row.plate_cut_end, 'bottom' in side])
                    elif side in analytic_names:
                        label = tr(analytic_names[side]).format(index=index)
                    elif side.startswith('villarceau-') and '-contact-' in side:
                        circle, contact = side.removeprefix('villarceau-').split('-contact-')
                        branch = '1' if circle == 'negative' else '2'
                        if contact in ('both-mixed-open', 'both-mixed-closed'):
                            label = tr('Inclined circle {branch}, two crossings' if row.closed
                                       else 'Inclined arc {branch}, two crossings with circle').format(branch=branch)
                        elif contact == 'both':
                            label = tr('Inclined arc {branch}, two interior crossings').format(branch=branch)
                        else:
                            label = tr('Inclined arc {branch}, crossing at {side}').format(
                                branch=branch, side='−U' if contact == 'minus' else '+U')
                    elif side.startswith(('sphere-pair/', 'sphere-patch-pair/')):
                        family, _, endpoints = side.partition('/')
                        if row.closed:
                            label = tr('Circle shared by both spheres')
                        else:
                            start, _, end = endpoints.partition('>')
                            boundaries = {
                                'first-lower': 'Lower latitude of first sphere',
                                'first-upper': 'Upper latitude of first sphere',
                                'second-lower': 'Lower latitude of second sphere',
                                'second-upper': 'Upper latitude of second sphere',
                                'first-meridian-start': 'Start meridian of first sphere',
                                'first-meridian-end': 'End meridian of first sphere',
                                'second-meridian-start': 'Start meridian of second sphere',
                                'second-meridian-end': 'End meridian of second sphere',
                            }
                            template = ('Trimmed spherical intersection arc {index}: {start} → {end}'
                                        if family == 'sphere-patch-pair' else
                                        'Spherical intersection arc {index}: {start} → {end}')
                            label = tr(template).format(
                                index=row.branch,
                                start=tr(boundaries[start.rpartition('-')[0]]),
                                end=tr(boundaries[end.rpartition('-')[0]]))
                    elif side.startswith('cone-window/'):
                        ends = side.split('/', 1)[1].split('>')
                        boundaries = {
                            'sector-start': 'Start edge of conical sector', 'sector-end': 'End edge of conical sector',
                            'plate-edge': 'Straight edge of cutting plate',
                            'window-first-rim': 'Window {number}: first circular rim',
                            'window-last-rim': 'Window {number}: last circular rim',
                            'window-start-rail': 'Window {number}: start rail',
                            'window-end-rail': 'Window {number}: end rail',
                        }
                        # Ordered branch i lies between window i-1 and window i.
                        start,end = (tr(boundaries[role]).format(number=number)
                                     for role,number in zip(ends,(row.branch-1,row.branch),strict=True))
                        label = tr('{start} → {end}').format(start=start,end=end)
                    elif side.startswith('cylinder-two-window/'):
                        ends = side.split('/', 1)[1].split('>')
                        windows = ('', '1') if row.branch == 1 else ('1', '2') if row.branch == 2 else ('2', '')
                        boundaries = {
                            'sector-start': 'Sector start side', 'sector-end': 'Sector end side',
                            'plate-edge': 'Plate edge',
                            'bottom': 'Window {number}: lower rim', 'top': 'Window {number}: upper rim',
                            'start-rail': 'Window {number}: start rail', 'end-rail': 'Window {number}: end rail',
                        }
                        start, end = (tr(boundaries[role]).format(number=number)
                                      for role, number in zip(ends, windows, strict=True))
                        label = tr('{start} → {end}').format(start=start, end=end)
                    elif side.startswith('sphere-band-trim-'):
                        owners, sector = side.removeprefix('sphere-band-trim-').split('-sector-')
                        ends = {'p': tr('Plate edge'), 'l': tr('Lower latitude'), 'h': tr('Upper latitude')}
                        label = tr('Spherical band arc {sector}: {start} → {end}').format(
                            sector=sector, start=ends[owners[0]], end=ends[owners[1]])
                    elif side.startswith('sphere-trim-'):
                        owners, sector = side.removeprefix('sphere-trim-').split('-sector-')
                        ends = {'p': tr('Plate edge'), 'l': tr('First meridian'), 'h': tr('Second meridian')}
                        label = tr('Spherical sector arc {sector}: {start} → {end}').format(
                            sector=sector, start=ends[owners[0]], end=ends[owners[1]])
                    elif side.startswith('sphere-plane-sector-'):
                        sector = side.rsplit('-', 1)[-1]
                        _, _, orientation = index.partition('|')
                        if orientation in ('forward', 'reverse'):
                            direction = tr('Forward arc direction' if orientation == 'forward' else 'Reverse arc direction')
                            label = tr('Tracked spherical arc, sector {sector} · {direction}').format(
                                sector=sector, direction=direction)
                        else:
                            label = tr('Spherical section arc, sector {sector}').format(sector=sector)
                    elif side.startswith(('tube-negative-sector-', 'tube-positive-sector-')):
                        heading = ('Negative tube arc, sector {sector}' if side.startswith('tube-negative-')
                                   else 'Positive tube arc, sector {sector}')
                        label = tr(heading).format(sector=side.rsplit('-', 1)[-1])
                    elif side.startswith(('torus-inner-sector-', 'torus-outer-sector-')):
                        heading = ('Inner torus arc, sector {sector}' if side.startswith('torus-inner-')
                                   else 'Outer torus arc, sector {sector}')
                        label = tr(heading).format(sector=side.rsplit('-', 1)[-1])
                    else:
                        sector, _, sense = side.partition('-')
                        heading = 'Entry rail {index}, sector {sector}' if sense == 'enter' else 'Exit rail {index}, sector {sector}'
                        label = tr(heading).format(index=index, sector=sector.removeprefix('q'))
                elif row.nesting_depth == 0:
                    label = tr('Outer section loop')
                elif row.nesting_depth is not None:
                    label = tr('Inner section loop {index}').format(index=row.nesting_depth)
                else:
                    state = tr('Closed curve') if row.closed else tr('Open curve')
                    label = tr('Curve {index}: {type}').format(index=row.branch, type=state)
                if row.target_name:
                    label = tr('{target} · Face {face} · {curve}').format(
                        target=row.target_name, face=row.face_number, curve=label)
                elif any(record.support != row.support for record in rows):
                    label = tr('Face {face} · {curve}').format(face=row.support, curve=label)
                if row.source_number is not None:
                    label = tr('Source {source} · {curve}').format(source=row.source_number,curve=label)
                corner_notes = []
                for index, corner in row.cylinder_corners:
                    side, rim = corner.split('-')
                    corner_notes.append(tr('Fixed cylinder corner at {endpoint}: {side} / {rim}').format(
                        endpoint=tr('path start' if index == 0 else 'path end'),
                        side=tr(_CLAMP_LABELS[f'cylinder-azimuth-{side}']),
                        rim=tr(_CLAMP_LABELS['cylinder-upper-rim' if rim == 'top' else 'cylinder-lower-rim'])))
                if corner_notes:
                    label = ' · '.join((label, *corner_notes))
                locale = self.locale()
                length = locale.toString(row.length, 'f', 3)
                edges_tip = tr('Native edge count: {count}').format(count=row.pieces)
                tips = (edges_tip,)
                detail = label
                if reversing_role:
                    detail = _reversing_sketch_detail(tr, row.analytic_role.split('/', 1)[1])
                if row.spline_endpoints:
                    detail = _spline_endpoint_detail(tr,row.spline_endpoints)
                    label = tr('Spline branch {index}: reviewed ends').format(index=row.branch)
                if row.tracked_trim_ends:
                    endpoint_faces = (tr('first face'), tr('second face'))
                    ends = [endpoint_faces[index] for index in row.tracked_trim_ends]
                    label = tr('Exact circular arc {index}: original trim edges'
                               if (row.analytic_role or '').startswith('revolution-plane:') else
                               'Ellipse arc {index}: original trim edges' if row.tracked_ellipse_arc else
                               'Curve {index}: original trim edges').format(index=row.branch)
                    round_notes = []
                    for endpoint, opening in enumerate(row.tracked_round_openings):
                        if opening is None:
                            continue
                        number, kind = opening
                        name = tr('Original circular opening {index}' if kind == 'CIRCLE'
                                  else 'Original elliptical opening {index}').format(index=number)
                        ends[endpoint] = f'{ends[endpoint]} / {name}'
                        round_notes.append(name)
                    if round_notes:
                        label = ' · '.join((label, *round_notes))
                        tips += (tr('The same opening number identifies the same saved physical edge on neighboring curves.'),)
                    detail = tr('Start: {start}; end: {end}').format(start=ends[0], end=ends[1])
                    if row.tracked_periodic_seams:
                        label = tr('Curve {index}: original trims and periodic seam').format(index=row.branch)
                        joins = ', '.join(endpoint_faces[number] for number in row.tracked_periodic_seams)
                        detail += ' · ' + tr('Periodic seam joins: {faces}').format(faces=joins)
                        tips += (tr('Purple marks the original periodic seam and its join.'),)
                if row.tracked_closed_seam is not None:
                    label = tr('Closed spline {index}: original periodic seam').format(index=row.branch)
                    detail = tr('Single periodic anchor: {face}; closed curve has no open ends.').format(
                        face=(tr('first face'), tr('second face'))[row.tracked_closed_seam])
                    tips += (tr('Purple marks the original periodic seam and its single closed-curve anchor.'),)
                if row.tracked_interior_reference:
                    label = tr('Closed interior curve {index}: reference only').format(index=row.branch)
                    detail = tr('Independent chart region; no physical seam or open ends.'
                                if row.tracked_partitioned_reference else 'Unique closed crossing; no physical seam or open ends.')
                    tips += (tr('The native parameter seam is not a physical anchor or Pipe path.'),)
                if row.axial_rims:
                    order = ' → '.join(tr(_AXIAL_RIM_LABELS[role]) for role in row.axial_rims)
                    detail = f'{label} · {order}'
                    tips += (tr('Along the cylinder axis: amber marks the lower rim, cyan the upper rim.'),)
                if row.spline_endpoints or row.tracked_trim_ends or (row.analytic_role or '').startswith(('cylinder-two-window/','cone-window/')):
                    tips += (tr('Amber marks the start edge; cyan marks the end edge.'),)
                item = self.rows.review_item(title=label, detail=detail, length=length, key=row.key,
                                             tooltip_lines=tips)
                self.rows.addTopLevelItem(item)
                opening_roles = ordered_opening_roles(piece.role for piece in row.details)
                openings = {role: i for i, role in enumerate(opening_roles, 1)}
                if row.preserve_opening_numbers:
                    openings = {role: int(role.split(':')[1]) for role in opening_roles}
                for i, piece in enumerate(row.details, 1):
                    text, detail = _piece_labels(tr, i, piece, openings)
                    child = self.rows.review_item(title=text, detail=detail, key=piece.key,
                                                  length=locale.toString(piece.length, 'f', 3))
                    item.addChild(child)
                if row.details and expansion.get(row.key, len(rows) == 1 and _shows_boundary_by_default(row)):
                    item.setExpanded(True)
        count = _reviewed_openings(rows)
        if count:
            self._idle_note = self.circle_note.format(count=count)
        elif any(_has_circular_boundary(row) for row in rows):
            self._idle_note = self.outer_note
        else:
            self._idle_note = self.details_note if details_visible else self.base_note
        self._refresh_selection_note()
        self.clear.setEnabled(False)
        self.setVisible(bool(rows))

    def _refresh_selection_note(self):
        details = self.rows.selected_details()
        if details is None:
            self.note.setText(self._idle_note)
            return
        path, measure = details
        self.note.setText(self.translate('{curve} · {length}').format(curve=path, length=measure))

    def _hover_item(self, item, _column):
        hover = getattr(self.session, 'hover_trim_section', None)
        if hover is not None:
            hover(item.data(0, QtCore.Qt.UserRole))

    def eventFilter(self, watched, event):
        if watched is self.rows.viewport() and event.type() in (QtCore.QEvent.Leave, QtCore.QEvent.MouseMove):
            if event.type() == QtCore.QEvent.Leave or self.rows.itemAt(event.position().toPoint()) is None:
                hover = getattr(self.session, 'hover_trim_section', None)
                if hover is not None:
                    hover(None)
        return super().eventFilter(watched, event)

    def _selection_changed(self):
        self._refresh_selection_note()
        items = self.rows.selectedItems()
        self.clear.setEnabled(bool(items))
        if self.session is not None:
            self.session.highlight_section(items[0].data(0, QtCore.Qt.UserRole) if items else None)

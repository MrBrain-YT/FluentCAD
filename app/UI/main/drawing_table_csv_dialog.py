"""Review and guard a CSV export from a specific active drawing sheet."""

from pathlib import Path

from PySide6 import QtCore,QtWidgets

from UI.main.drawing_dimension_dialog import validate_drawing_sheet
from UI.main.export_overwrite_review import review_export_targets
from UI.main.external_component_commands import _document_context,_translate
from UI.model.drawing_annotations import DRAWING_ANNOTATIONS_KIND
from UI.model.drawing_table_csv import CIRCULAR_CSV_HEADER,circular_table_rows,write_circular_table_csv


class DrawingTableReview(QtWidgets.QDialog):
    def __init__(self,parent,views,read,tr):
        super().__init__(parent)
        self.setObjectName('reviewDrawingTableCSV')
        self.setProperty('anchorUnderCube',True)
        self.setWindowTitle(tr('Export Circular Tables CSV'))
        self.read,self.translate=read,tr
        self.rows=()
        self.pin=None
        self.base=QtWidgets.QComboBox()
        for key,label in views:
            self.base.addItem(label,key)
        self.table=QtWidgets.QTableWidget(0,len(CIRCULAR_CSV_HEADER))
        self.table.setHorizontalHeaderLabels([tr('Table'),tr('ID'),'X (mm)','Y (mm)','⌀ (mm)'])
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        self.table.setMinimumHeight(190)
        self.message=QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
        self.ok=buttons.button(QtWidgets.QDialogButtonBox.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form=QtWidgets.QFormLayout(self)
        form.addRow(tr('Base drawing view'),self.base)
        form.addRow(self.table)
        form.addRow(self.message)
        form.addRow(buttons)
        self.base.currentIndexChanged.connect(self.review)
        self.review()

    def review(self,*_):
        self.rows=()
        self.pin=None
        self.table.setRowCount(0)
        self.ok.setEnabled(False)
        try:
            rows,pin=self.read(self.base.currentData())
            self.table.setRowCount(len(rows))
            for i,row in enumerate(rows):
                for j,value in enumerate(row):
                    cell=QtWidgets.QTableWidgetItem(format(value,'.10g') if isinstance(value,float) else str(value))
                    self.table.setItem(i,j,cell)
            self.rows,self.pin=rows,pin
            self.message.setText(self.translate('Reviewed circular elements: {count}. All values are in model millimetres.').
                                 format(count=len(rows)))
            self.ok.setEnabled(bool(rows))
        except (ValueError,RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))

    def accept(self):
        if self.rows and self.pin is not None:
            super().accept()


def export_drawing_table_csv(owner):
    tr=_translate(owner)
    manager=owner.action_manager
    context=_document_context(owner)
    graph=context[1]
    if graph is None or not owner._direct_model_allowed():
        return False
    views=[]
    for step in graph.features:
        if step.kind!=DRAWING_ANNOTATIONS_KIND or step.suppressed:
            continue
        base=graph.feature_step(step.input_id)
        if base is not None:
            views.append((step.id,base.name))
    if not views:
        owner.report_status(tr('Create a reviewed circular feature table first.'))
        return False
    revision=graph.to_data()

    def check(pin=None):
        if (owner.action_manager is not manager or graph.to_data()!=revision
                or not all(a is b for a,b in zip(context,_document_context(owner),strict=True))
                or pin is not None and graph.results.get(pin[0]) is not pin[1]):
            raise ValueError('The drawing changed. Review the circular tables again.')

    def read(identity):
        check()
        step=graph.feature_step(identity)
        value=graph.results.get(identity)
        if step is None or value is None:
            raise ValueError('Repair the blocked drawing annotations before exporting the table.')
        validate_drawing_sheet(graph,step.input_id)
        return circular_table_rows(value),(identity,value)

    review=DrawingTableReview(owner.window,views,read,tr)
    try:
        if owner.exec_viewport_tool(review)!=QtWidgets.QDialog.Accepted or review.pin is None:
            return False
        pin=review.pin
        check(pin)
        dialog=QtWidgets.QFileDialog(owner.window,tr('Export Circular Tables CSV'),'Circular features.csv',
                                     tr('CSV table (*.csv)'))
        dialog.setAcceptMode(QtWidgets.QFileDialog.AcceptMode.AcceptSave)
        dialog.setDefaultSuffix('csv')
        dialog.setOption(QtWidgets.QFileDialog.Option.DontConfirmOverwrite)
        try:
            choices=dialog.selectedFiles() if dialog.exec()==QtWidgets.QDialog.Accepted else ()
        finally:
            dialog.deleteLater()
        if not choices:
            return False
        check(pin)
        target=Path(choices[0]).absolute()
        if not target.suffix:
            target=target.with_suffix('.csv')
        if target.suffix.casefold()!='.csv':
            raise ValueError('Choose a .csv filename for the circular tables.')
        unchanged=review_export_targets(owner,(target,),identity='drawingTableCsvOverwrite',
                                        title=tr('Export Circular Tables CSV'),
                                        prompt='Replace the existing circular tables CSV?',translate=tr)
        if unchanged is None:
            return False
        def guard():
            check(pin)
            unchanged()
        write_circular_table_csv(target,review.rows,guard)
        owner.report_status(tr('Circular tables exported: {name}').format(name=target.name))
        return True
    except (OSError,ValueError,RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    finally:
        review.deleteLater()

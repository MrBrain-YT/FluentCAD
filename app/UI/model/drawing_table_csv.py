"""Portable exact model-coordinate data from reviewed circular feature tables."""

import csv
from io import StringIO
import math
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from UI.model.drawing_annotations import SheetAnnotations

CIRCULAR_CSV_HEADER=('table','id','x_mm','y_mm','diameter_mm')
_LABEL=re.compile(r'[A-Za-zА-Яа-яЁё]{1,3}[1-9][0-9]{0,2}')


def circular_table_rows(annotations):
    """Emit only feature identifiers and numeric values; no formula-like raw notes."""
    if not isinstance(annotations,SheetAnnotations):
        raise ValueError('Create a reviewed circular feature table first.')
    result=[]
    tables=tuple(item for item in annotations.items if item.mode=='table')
    for number,item in enumerate(tables,1):
        if len(item.values_mm)!=3*len(item.ticks) or not item.ticks:
            raise ValueError('The reviewed circular table is incomplete.')
        for i,tag in enumerate(item.ticks):
            x,y,diameter=item.values_mm[3*i:3*i+3]
            if (not _LABEL.fullmatch(tag.caption) or not all(math.isfinite(v) for v in (x,y,diameter))
                    or diameter<=0.):
                raise ValueError('The reviewed circular table has an invalid coordinate or identifier.')
            result.append((number,tag.caption, x,y,diameter))
    if not result:
        raise ValueError('Create a reviewed circular feature table first.')
    return tuple(result)


def circular_table_csv(rows):
    """Use UTF-8 BOM for Cyrillic labels in spreadsheet importers."""
    out=StringIO(newline='')
    writer=csv.writer(out,lineterminator='\r\n')
    writer.writerow(CIRCULAR_CSV_HEADER)
    for table,tag,x,y,d in rows:
        writer.writerow((table,tag,*(format(0. if abs(v)<1.e-12 else v,'.12g') for v in (x,y,d))))
    return out.getvalue().encode('utf-8-sig')


def write_circular_table_csv(path,rows,before_replace):
    target=Path(path)
    if target.suffix.casefold()!='.csv':
        raise ValueError('Choose a .csv filename for the circular tables.')
    temporary=None
    try:
        with NamedTemporaryFile(dir=target.parent,prefix='.drawing-table-',suffix='.tmp',delete=False) as out:
            temporary=Path(out.name)
            out.write(circular_table_csv(rows))
        before_replace()
        temporary.replace(target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return target

"""Bounded sampling of exact, parallel native section footprints."""

import csv
from dataclasses import dataclass
from io import StringIO
from math import isfinite

from UI.model.document_units import LENGTH_UNITS
from UI.model.section_analysis import CutPlane
from UI.model.section_measurement import MAX_SECTION_BODIES, measure_sections


_MAX_STATIONS = 33
_MAX_WORK = 192
_MIN_SPACING_MM = 1.e-6
_MAX_OFFSET_MM = 1.e9


@dataclass(frozen=True)
class SectionStationPlan:
    first_mm: float
    last_mm: float
    count: int

    def __post_init__(self):
        if (type(self.count) is not int or not 2 <= self.count <= _MAX_STATIONS
                or any(type(v) not in (int, float) or not isfinite(v) or abs(v) > _MAX_OFFSET_MM
                       for v in (self.first_mm, self.last_mm))):
            raise ValueError('Enter 2–33 stations with finite section offsets.')
        if (self.last_mm - self.first_mm) / (self.count - 1) < _MIN_SPACING_MM:
            raise ValueError('Station offsets must increase and be at least one micrometer apart.')

    @property
    def offsets(self):
        span = self.last_mm - self.first_mm
        intermediate = (self.first_mm + span * index / (self.count - 1) for index in range(1, self.count - 1))
        return (float(self.first_mm), *intermediate, float(self.last_mm))


@dataclass(frozen=True)
class SectionStation:
    offset_mm: float
    area_mm2: float
    perimeter_mm: float
    regions: int
    holes: int


def check_section_station_work(plan, entries):
    if not isinstance(plan, SectionStationPlan):
        raise ValueError('Choose a valid section station interval.')
    if not 1 <= len(entries) <= MAX_SECTION_BODIES:
        raise ValueError('Section measurement supports 1–32 visible solid bodies.')
    if len(entries) * plan.count > _MAX_WORK:
        raise ValueError('There are too many body/station combinations. Reduce stations or hide bodies.')


def section_station_plane(zero_cut, offset_mm):
    if (type(offset_mm) not in (int, float) or not isfinite(offset_mm) or abs(offset_mm) > _MAX_OFFSET_MM
            or not isinstance(zero_cut, CutPlane)):
        raise ValueError('Choose a valid section plane and offset.')
    origin = tuple(value + offset_mm * direction for value, direction in zip(zero_cut.origin, zero_cut.normal, strict=True))
    return CutPlane(origin, zero_cut.normal, zero_cut.x_axis, zero_cut.y_axis, zero_cut.retained_normal)


def measure_section_station(entries, zero_cut, offset_mm):
    cut = section_station_plane(zero_cut, offset_mm)
    # Every row is the combined footprint; an overlap must not count twice.
    result = measure_sections(entries, cut, unite=True).union
    return SectionStation(offset_mm, result.area_mm2, result.perimeter_mm, result.islands, result.holes)


def _number(value):
    return format(value or 0., '.12g')


def station_table(rows, units, translate):
    scale = LENGTH_UNITS[units]
    header = (translate('Offset') + f' ({units})', translate('Area') + f' ({units}²)',
              translate('Perimeter') + f' ({units})', translate('Regions'), translate('Holes'))
    values = tuple((_number(row.offset_mm / scale), _number(row.area_mm2 / scale ** 2),
                    _number(row.perimeter_mm / scale), str(row.regions), str(row.holes)) for row in rows)
    return header, values


def station_csv(rows, units):
    if not 2 <= len(rows) <= _MAX_STATIONS:
        raise ValueError('Complete the station series before exporting.')
    scale = LENGTH_UNITS[units]
    stream = StringIO(newline='')
    writer = csv.writer(stream, lineterminator='\r\n')
    writer.writerow([f'offset_{units}', f'area_{units}2', f'perimeter_{units}', 'regions', 'holes'])
    for row in rows:
        writer.writerow([_number(row.offset_mm / scale), _number(row.area_mm2 / scale ** 2),
                         _number(row.perimeter_mm / scale), row.regions, row.holes])
    return stream.getvalue()

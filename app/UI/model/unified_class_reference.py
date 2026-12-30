"""Provenance for historical cosmetic limits, not present-day fit certification."""
from dataclasses import dataclass


CIRCULAR_479_URL = 'https://nvlpubs.nist.gov/nistpubs/Legacy/circ/nbscircular479.pdf'
H28_1969_URL = 'https://nvlpubs.nist.gov/nistpubs/Legacy/hb/nbshandbook28-1969p1.pdf'
H28_1957_URL = 'https://nvlpubs.nist.gov/nistpubs/Legacy/hb/nbshandbook28supp1957pt1.pdf'


@dataclass(frozen=True)
class HistoricalUnifiedReference:
    publication: str
    url: str
    table: str
    printed_page: int | str
    nominal_engagement: bool = False
    provisional_minor_limits: bool = False
    uncoated_external_limits: bool = False
    three_place_minor_limits: bool = False


CIRCULAR_479_REFERENCES = {
    (False, 'UNC'): HistoricalUnifiedReference('NBS Circular 479 (1949)', CIRCULAR_479_URL, '4', 22, True),
    (True, 'UNC'): HistoricalUnifiedReference('NBS Circular 479 (1949)', CIRCULAR_479_URL, '5', 24, True),
    (False, 'UNF'): HistoricalUnifiedReference('NBS Circular 479 (1949)', CIRCULAR_479_URL, '6', 26, True),
    (True, 'UNF'): HistoricalUnifiedReference('NBS Circular 479 (1949)', CIRCULAR_479_URL, '7', 27, True),
}
H28_1957 = HistoricalUnifiedReference('NBS Handbook H28 (1957), Part I', H28_1957_URL, 'III.10', 27)
H28_1957_PROVISIONAL_MINOR = HistoricalUnifiedReference(
    H28_1957.publication, H28_1957.url, H28_1957.table, H28_1957.printed_page, provisional_minor_limits=True)

H28_1969 = HistoricalUnifiedReference('NBS Handbook H28 (1969), Part I', H28_1969_URL, '2.21', '2.26')
H28_1969_UNCOATED = HistoricalUnifiedReference(
    H28_1969.publication, H28_1969.url, H28_1969.table, H28_1969.printed_page, uncoated_external_limits=True)
H28_1969_THREE_PLACE = HistoricalUnifiedReference(
    H28_1969.publication, H28_1969.url, H28_1969.table, H28_1969.printed_page, three_place_minor_limits=True)

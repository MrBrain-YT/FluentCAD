"""Provenance for historical cosmetic limits, not present-day fit certification."""
from dataclasses import dataclass


CIRCULAR_479_URL = 'https://nvlpubs.nist.gov/nistpubs/Legacy/circ/nbscircular479.pdf'
H28_1957_URL = 'https://nvlpubs.nist.gov/nistpubs/Legacy/hb/nbshandbook28supp1957pt1.pdf'


@dataclass(frozen=True)
class HistoricalUnifiedReference:
    publication: str
    url: str
    table: str
    printed_page: int
    nominal_engagement: bool = False
    provisional_minor_limits: bool = False


CIRCULAR_479_REFERENCES = {
    (False, 'UNC'): HistoricalUnifiedReference('NBS Circular 479 (1949)', CIRCULAR_479_URL, '4', 22, True),
    (True, 'UNC'): HistoricalUnifiedReference('NBS Circular 479 (1949)', CIRCULAR_479_URL, '5', 24, True),
    (False, 'UNF'): HistoricalUnifiedReference('NBS Circular 479 (1949)', CIRCULAR_479_URL, '6', 26, True),
    (True, 'UNF'): HistoricalUnifiedReference('NBS Circular 479 (1949)', CIRCULAR_479_URL, '7', 27, True),
}
H28_1957 = HistoricalUnifiedReference('NBS Handbook H28 (1957), Part I', H28_1957_URL, 'III.10', 27)
H28_1957_PROVISIONAL_MINOR = HistoricalUnifiedReference(
    H28_1957.publication, H28_1957.url, H28_1957.table, H28_1957.printed_page, provisional_minor_limits=True)

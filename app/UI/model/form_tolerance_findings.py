"""One measured OCC tolerance finding with verified native owners."""
from dataclasses import dataclass

from UI.model.form_bridge_quilt import FormQuiltIssue


@dataclass(frozen=True, slots=True)
class FormToleranceFinding:
    kind: str
    measured_mm: float
    limit_mm: float
    boundaries: tuple = ()
    features: tuple = ()
    point: tuple | None = None

    @property
    def key(self):
        return self.kind,tuple((item.feature_id,item.side) for item in self.boundaries),self.features

    def issue(self, message):
        return FormQuiltIssue('tolerance-'+self.kind,message,self.features,self.boundaries)


def ordered_tolerance_findings(findings):
    """Stable order by certified ownership, never by native explorer index."""
    return tuple(sorted(findings,key=lambda finding:finding.key))

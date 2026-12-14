"""Compare exact solid overlaps at the installed and proposed assembly poses."""

from dataclasses import dataclass
from math import isclose

from UI.model.interference import InterferenceIssue, InterferenceProbe


@dataclass(frozen=True)
class PositionOverlap:
    key: tuple[int, int]
    names: tuple[str, str]
    kind: str
    previous_volume: float
    proposed_volume: float
    proposed_result: object = None


@dataclass(frozen=True)
class PositionOverlapReport:
    rows: tuple[PositionOverlap, ...]
    issues: tuple[InterferenceIssue, ...]
    evaluated: int

    @property
    def proposed_count(self):
        return sum(row.proposed_volume > 0. for row in self.rows)


class PositionOverlapScan:
    """Process candidates cooperatively. This is not a collision or path test."""

    def __init__(self, before, proposed, groups, moved_groups):
        before, proposed = tuple(before), tuple(proposed)
        old_names = {body.identity: body.name for body in before}
        new_names = {body.identity: body.name for body in proposed}
        if len(old_names) != len(before) or len(new_names) != len(proposed) or old_names != new_names:
            raise ValueError('The overlap review needs the same identified bodies at both poses.')
        groups = tuple(tuple(group) for group in groups)
        moves = set(moved_groups)
        flat = [body for group in groups for body in group]
        if (not moves or any(type(index) is not int or not 0 <= index < len(groups) for index in moves)
                or not all(groups) or len(set(flat)) != len(flat) or set(flat) - old_names.keys()):
            raise ValueError('The overlap review needs disjoint groups and at least one moved component.')
        self._names = old_names
        self._ownership = {body: index for index, group in enumerate(groups) for body in group}
        self._moves = {body for index in moves for body in groups[index]}
        self._probes = (InterferenceProbe(before), InterferenceProbe(proposed))
        self._reports = ({}, {})
        self._unknown = set()
        self._checked = 0
        self._scan = self._scan_checks()
        self.report = None
        self._fatal = tuple(issue for probe in self._probes for issue in probe.setup_issues)

    def relevant_pair(self, left, right):
        if left not in self._moves and right not in self._moves:
            return False
        return self._ownership.get(left) != self._ownership.get(right)

    def _scan_checks(self):
        for pose, probe in enumerate(self._probes):
            for check in probe.checks(pair_filter=self.relevant_pair):
                yield pose, check

    def advance(self):
        """Process one broad-phase candidate. Return the number visited, or None when done."""
        if self.report is not None:
            return None
        try:
            pose, check = next(self._scan)
        except StopIteration:
            self.report = self._build_report()
            return None
        self._checked += 1
        if check.issue is not None:
            self._unknown.add(check.key)
        if check.issue is not None or check.result is not None:
            self._reports[pose][check.key] = check
        return self._checked

    def _build_report(self):
        previous, proposed = self._reports
        issues, rows = list(self._fatal), []
        for key in sorted(self._unknown):
            names = tuple(self._names[index] for index in key)
            messages = []
            for side in (previous, proposed):
                if (entry := side.get(key)) is not None and entry.issue is not None:
                    messages.append(entry.issue.message)
            issues.append(InterferenceIssue(names, '; '.join(dict.fromkeys(messages))))
        # A bound failure invalidates any "new" or "cleared" claim involving
        # that body. Keep the failure in diagnostics rather than assuming an
        # absent pair was proved clear. Bounds failures are exceptional; a
        # partial report overall would not reliably identify such a pair.
        if self._fatal:
            return PositionOverlapReport((), tuple(issues), self._checked)
        for key in sorted((previous.keys() | proposed.keys()) - self._unknown):
            a, b = previous.get(key), proposed.get(key)
            start = a.result.volume_mm3 if a is not None else 0.
            end = b.result.volume_mm3 if b is not None else 0.
            if start <= 0.:
                label = 'new'
            elif end <= 0.:
                label = 'cleared'
            elif isclose(start, end, rel_tol=1.e-7, abs_tol=1.e-12):
                label = 'unchanged'
            else:
                label = 'increased' if end > start else 'reduced'
            rows.append(PositionOverlap(key, tuple(self._names[index] for index in key),
                                        label, start, end, b.result if b is not None else None))
        return PositionOverlapReport(tuple(rows), tuple(issues), self._checked)

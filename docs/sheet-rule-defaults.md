# Sheet rule defaults

A Base Flange rule saves its name and thickness, and optionally a
default inside bend radius and a K-factor. The radius accepts a value in
document units or an expression. A blank radius keeps the standard
Edge Flange default. A blank K-factor keeps the standard value of 0.5.

A newly created Edge Flange starts with the base rule's radius, if set.
New Unfold and Flat Pattern operations start with the rule's K-factor.
These are editable defaults, not automatic overrides of already
authored bends or saved patterns. The chosen values are saved with each
operation. Rules follow the corresponding Base Flange; this is not a
shared catalog across documents. Legacy rules continue to load.

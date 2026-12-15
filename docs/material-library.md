# Materials library

Use **Tools → Materials → Manage Materials** to keep a local library of physical
material presets. **Reference Materials** lists a small read-only set of
nominal densities; search by name, family, or density. To customize a reference,
select it and choose **Duplicate Material**. **My Materials** lets you create,
edit or remove your own entries. **Save Library** keeps the changes on this
computer, while **Cancel** discards the draft.

For a parametric solid, open **Physical Material → Choose From Library** and
select a reference or local preset. This only fills the name and density.
Confirm the Physical Material dialog to apply the assignment. The project
saves a copy of those values, so changes to the local library cannot silently
change the mass of an existing design. Settings are local; assignments travel
with the project. Appearance and geometry are independent of the physical
assignment.

Reference values are nominal mass-estimation inputs, not specifications for
an alloy, polymer grade, manufactured part, or structural simulation.
See [NIST's STAR material composition tables](https://physics.nist.gov/cgi-bin/Star/compos.pl)
for the referenced substances. Use the actual grade's data sheet or a measured
density when precision matters. The workflow was informed by
[Autodesk Fusion's material browser documentation](https://help.autodesk.com/cloudhelp/ENU/Fusion-Model/files/SLD-MANAGE-MATERIALS.htm);
no Autodesk material assets are used.

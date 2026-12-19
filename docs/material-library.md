# Materials library

Use **Tools → Materials → Manage Materials** to keep a local library of physical
material presets. **Reference Materials** lists a small read-only set of
nominal densities; search by name, family, or density. To customize a reference,
select it and choose **Duplicate Material**. **My Materials** lets you create,
edit or remove your own entries. **Save Library** keeps the changes on this
computer, while **Cancel** discards the draft.

For a solid, open **Physical Material → Choose From Library** and
select a reference or local preset. This only fills the name and density.
Confirm the Physical Material dialog to apply the assignment. The project
saves a copy of those values, so changes to the local library cannot silently
change the mass of an existing design. Settings are local; assignments travel
with the project. Appearance and geometry are independent of the physical
assignment.

In the Modeling workspace, you can drag a saved material from **Manage
Materials** onto a body or an independent component in the Browser. This
opens the assignment panel for review; a drop alone never changes a
project. **Favorites** are local shortcuts and do not assign a material.

If a snapshot has no body IDs, the review explains that applying uses a frozen
base with stable IDs. The original geometry and snapshot history are retained,
and Undo restores the previous model. Ambiguous bodies are not assigned a
material. The component properties panel counts area and volume separately for
each body and shows mass and center of mass only when all bodies have densities.

Reference values are nominal mass-estimation inputs, not specifications for
an alloy, polymer grade, manufactured part, or structural simulation.
See [NIST's STAR material composition tables](https://physics.nist.gov/cgi-bin/Star/compos.pl)
for the referenced substances. Use the actual grade's data sheet or a measured
density when precision matters. The workflow was informed by
[Autodesk Fusion's material browser documentation](https://help.autodesk.com/cloudhelp/ENU/Fusion-Model/files/SLD-MANAGE-MATERIALS.htm);
no Autodesk material assets are used.

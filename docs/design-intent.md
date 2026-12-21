# Design types in FluentCAD

Use **File → New Design…** to open a new tab with one of three types. **Ctrl+N** uses the type chosen in **Preferences → Modeling → Default document type**. Creating a tab does not repurpose the current model.

- **Part Design** authors a single root component, which can contain multiple sketches, bodies or surfaces. To use it in another document, save the part as .fcad and insert it as an external component.
- **Assembly Design** starts empty and adds saved parts as external occurrences. Placement and supported pair relationships use the actual pinned bodies. Surface, mesh, sheet-metal and plastic authoring tabs are hidden; author the geometry in a part and insert it instead. Internal components and breaking a link into a local editable component are not supported in Assembly Design.
- **Hybrid Design** keeps the existing workflow for authoring geometry and combining both internal and external components. Existing archives without an explicit design type remain Hybrid Designs.

The graph rejects incompatible operations before committing history. Typed archives use a newer snapshot version so earlier releases do not silently open and resave the model without its design type. Tab state, the main graph, its undo/redo history, and recovery drafts retain the same type. The design chooser and default document type follow the distinctions described in [Autodesk's design documentation](https://help.autodesk.com/cloudhelp/ENU/Fusion-Designs/files/ASM-CREATE-DESIGN.htm); FluentCAD stores a native .fcad project and does not create an Autodesk file or cloud document.

# FluentCAD Components: milestone 1

Scope: initial real ownership workflow for Fusion reference 0731, 0732, 0734, 0735. Not an Assembly workspace, Joint, external reference, shared-instance rendering, component activation, or multi-document design type.

## Model and invariants

- A **definition** owns local design entities. Its opaque immutable ID is not its display name, a feature ID, an OCC address or a Browser row. The implicit root definition owns all as-yet-unassigned bodies.
- An **occurrence** names an instance of a definition under a parent. It has a separate opaque ID, parent route, and rigid local pose. Milestone 1 creates one identity-positioned root occurrence per new definition; do not offer a second occurrence (there is no independent placement/picking renderer yet). Each occurrence initializes a separate root-aligned coordinate frame without changing world geometry.
- A **body attachment** maps the exact stable B-rep lineage ID to the definition, not to the occurrence or face index. Move to Component reassigns ownership only and preserves OCC shape, transforms, colors, materials, individual visibility, and topology references. A component may be empty.
- A missing or ambiguous B-rep lineage is never matched by a name, cached row, volume, bounds or nearest surface. Reject assignment at command entry; during replay, mark the ownership event blocked on missing input rather than corrupting the entire design. If an already assigned identity disappears at a later topology event, leave its attachment dormant, don't redirect it to split children. A new or copied body defaults to root until reassigned. Stable combine target retains ownership, consumed tool does not.
- Component membership and defining/placement identity are document data, not appearance or a fake geometry actor. The first version still uses the existing canonical root aggregate B-rep for all operations; there is no active-component modeling context.

## First implementation

Use validated non-geometric FeatureGraph events, so component ownership participates in the same chronological Undo/Redo as body edits and is not an independently drifting view state. `component_create` introduces one definition and occurrence; `component_assign` anchors its body IDs to the actual producing feature and references the destination creation event (or null for root). Neither kind returns a solid. Graph projection at a Timeline boundary reads active events in order; body membership uses the last active assignment for the currently present immutable identity. Rollback and suppression must not rebucket bodies in the live graph. Avoid re-tessellation when changing only events over the same cached exact shape. Before broad release, block flatten/Direct Model conversion involving components until it can retain/rebase their checked references.

UI: Solid → Create → New Component enters a validated name. Browser adds an empty component row with real definition/occurrence IDs. Right-click one or several selected Body rows → Move to Component… shows only live destinations + Root. On acceptance, body rows move beneath their occurrence without geometry motion or duplicate rendering. Hide/show on a component simply applies the existing body-visibility intents to its members; individual eyes still work. No automatic transfer of sketches, construction planes, or physical mesh imports in this first milestone.

## Persistence and compatibility

Existing v1/v2/v3 archives use the implicit root and keep their current encoding. Archives containing component events in live, Undo/Redo, or sketch-draft graphs require a new v4 marker so a reader unaware of component data cannot open a mesh or exact B-rep, resave it, and silently strip ownership. This is independent of optional meshes and canvas. v4 saves, loads and preserves both ecosystems and existing return-tuple order. A valid recognized v4 compound can still be exported by a current reader through its unchanged exact STEP/B-rep path. Older releases must explicitly reject v4 and require upgrading, even if the only component event is in Undo/Redo.

Later: encapsulate a definition's native local outputs, scope parametric editing, and introduce independent occurrence transforms. A scene/pick/reference key then needs the occurrence route plus definition-body topology; never duplicate a body lineage token to imply two occurrences. External documents, versioned references and full assembling are separate milestones; Joints require a transform solver and constraint graph.

## Validation matrix

| Case | Must hold |
|---|---|
| Blank project → create an empty component | distinct persistent IDs; no B-rep fragment; exactly one Undo |
| Several bodies selected in Browser | atomic transfer; graph result identity and SHA of B-rep unchanged; no additional mesh work; affected rows transition from root / previous owner |
| Hide one or all component bodies, appearance and labels | same body IDs, body picks and context actions after reparenting; color/material unchanged and no duplicate geometry |
| Rigid subset Move, named parameter recomputation | the same lineage resolves the same owner; identity reuse, if unavailable, remains dormant |
| Copy/Pattern/Split/Combine/Remove | fresh or ambiguous output stays root; no body taken over by a geometrically similar sibling; deleted references preserved safely for Undo |
| Suppression/Timeline reorder | non-geometric blocked status where causal order no longer valid; no mutation of live state on rejected reorder |
| Undo/Redo around unrelated solid edits | chronological ownership restores together with canonical geometry; save/reopen retains both histories |
| Reorder body topology and file reopen | assignments match checked lineage, not body row index or OCC child order |
| v4 body + mesh + canvas; v4 only in redo | all resources roundtrip; 1–3 readers reject, existing 1–3 files are unchanged |
| Native Windows + Qt 150% and EGL | Browser selection, right-click menus and tree search retain root and nested body context |

### Локальная точка контекста сборки (№0754, частично)

1. В корне сборки выберите вершину отдельного примитива и создайте вспомогательную
   точку **Построить → Точка**. Точка должна предшествовать вставке внешнего компонента
   в истории. Опоры на внешнюю геометрию, проекции и зависимые точки не подходят.
2. Вставьте внешний компонент. Пока его вставка последняя в истории, откройте в
   браузере компонента **Создать точку контекста сборки…**. Выберите тот же сохранённый
   файл, что закреплён в сборке. Исходный файл не должен быть открыт в другой вкладке.
3. В диалоге выберите точку. Выбранная точка подсвечивается в сборке, а диалог
   показывает её координаты в системе компонента. Только **Сохранить источник и
   обновить сборку** записывает файл. В новом открытии источника сохранённая точка
   доступна без сборки, например как опора **Плоскости со смещением → До объекта**.
4. Измените положение компонента или исходную опорную точку и выберите **Обновить
   контекст сборки…**. Если источник был сохранён после локальной правки, сначала
   закрепите новую ревизию через **Получить последнюю версию из файла…**. Обновление
   сохраняет ID точки, чтобы связанные плоскости и эскизы обновились вместе с ней.

Поддерживается одна точка на исходный файл и явное ручное обновление из исходного
экземпляра. Ссылок на грани/рёбра и фоновой синхронизации нет. Сборка не сохраняется
на диск автоматически. Ctrl+Z в сборке откатывает только закреплённую ревизию; у
исходного файла отдельная история. Новый формат `.fcad` v69 нужен источнику, пока
точка есть в активной истории, Undo или Redo.

### Движение отдельного соединения (№0789–0794, частично)

- **Анимировать соединение…** в контекстном меню истории: кроме шарнира
  (Revolute), можно посмотреть ползун, цилиндрическое соединение, штифт в пазу,
  плоское и шаровое соединения. Выбирай одну координату или все доступные
  степени свободы. Отдельная координата движется по своему интервалу,
  остальные остаются в сохранённом положении. Если предел не задан, для
  предпросмотра используется ограниченный диапазон рядом с текущим значением.
- В диалоге перемещения штифта, плоского или шарового соединения пределы и покой
  задаются отдельно для каждой координаты. «Go to … Rest» только предлагает позу:
  она записывается, когда нажимаешь OK. Числовой ввод за пределами интервала
  отклоняется, а координата с совпавшими пределами неподвижна.
- Анимация временная: не переписывает историю и не двигает соседние соединения.
  Это не Animate Model и не контактный расчёт. Для модели с новыми ограничениями
  в активной истории или Undo/Redo нужен `.fcad` v70; старые форматы без них
  продолжают открываться.

### Связи → Соединения в браузере (№0816–0819)

В папке **Связи → Соединения** видны обычные и As-Built жёсткие соединения,
подвижные соединения и жёсткие группы. **Выбрать компоненты** подсвечивает тела
проверенных участников, включая многотельный компонент, а не всю сборку.
**Показать в истории**, редактирование, анимация и подавление используют те же
операции, что и история. Подавление можно отменить.

Значок видимости показывает символ в текущей системе координат соединения.
Наведение на строку подсвечивает уже видимый символ; показывать или прятать его
можно независимо от начала соединения и от механики. Символы по умолчанию скрыты,
а выбрав видимые, их можно сохранить в `.fcad` v71. Если нужно открыть сборку
в старой версии, сохрани копию с выключенными символами (другие новые функции
могут иметь собственные требования к формату).

**Shift+J** в окне модели открывает поддерживаемое жёсткое соединение по месту.
Здесь не добавлены новые типы по месту, контакт или расчёт цепочки соединений.

### Связь движения (№0796–0798, отдельная пара)

Сборка поддерживает один шарнир **Revolute** и один ползун **Slider** на
разных подвижных деталях и независимых опорах. В **Собрать → Связь движения…**
задай пару «угол → ход» и при необходимости включи обратное направление.
Например, при 90° и 3 мм с обратным направлением поворот на +90° от исходного
положения сдвигает ползун на −3 мм, а ввод хода в ползуне вычисляет обратное
изменение угла. Создание или изменение отношения не сдвигает детали.

Пределы обоих соединений действуют вместе: если второе соединение не может
достичь расчётной позиции, не меняется ни одно. Для углов вне свёрнутого
диапазона задай явные пределы шарнира. В браузере **Связи → Связи движения**
отношение можно подавить. Если после независимого движения позиции больше
не согласуются, отредактируй связь, чтобы принять текущие позиции за исходные,
затем восстанови её. Изменение позы пары отменяется одним Ctrl+Z.

Поддерживается одна связь между двумя независимыми соединениями, без цепочек
и контактного расчёта. «Анимировать соединение» остаётся предпросмотром одной
детали. Для такой пары или сохранённой связи нужен `.fcad` v72.

### Перемещение и фиксация нескольких компонентов (№0805–0807, частично)

1. Активируй корень сборки. В браузере выдели с Ctrl от двух до двенадцати
   независимых компонентов, созданных в этой сборке, и выбери **Переместить
   выбранные компоненты…**. Все тела выбранных компонентов должны быть видимы.
2. Выбери строку компонента в панели. Потяни стрелку или ручку плоскости в виде
   либо введи смещения XYZ в единицах проекта. Выбор другой строки не сбрасывает
   смещения. **Вернуть выбранный** восстанавливает одну строку; **Вернуть все
   положения** или Esc позволяют начать заново без записи в историю.
3. **Проверить пересечения** сравнивает реальные объёмы
   «до → после», включая скрытые тела сборки. Для выбранной пары подсвечивается
   объём пересечения в новом положении. Тела одного компонента между собой не
   сравниваются. Соприкосновение поверхностей без объёма не считается пересечением.
   Траектория не проверяется и движение не останавливается автоматически.
4. **Зафиксировать положения** записывает все смещения одним шагом. Ctrl+Z
   возвращает всю сборку в исходное состояние. Последний шаг фиксации можно
   отредактировать в истории; для более ранних шагов такого редактора пока нет.

Поддержано позиционирование по осям корня в проверенной истории твёрдых тел,
без вращения, вложенных или общих определений и без решения системы соединений.
Операция в текущей истории, Undo или Redo требует версии, читающей формат .fcad v73.
Оставь отдельную копию исходного файла, если он нужен в прежней версии.

Референсы поведения: [Capture/Revert Position](https://help.autodesk.com/cloudhelp/ENU/Fusion-Assemble/files/ASM-CAPTURE-POSITION.htm)
и [Interference](https://help.autodesk.com/cloudhelp/ENU/Fusion-Model/files/SLD-INTERFERENCE.htm).
Команда сравнения двух положений в панели FluentCAD не заменяет контактные наборы.

### Перемещение с поворотом (№0805–0807, частично)

В браузере выбери от одного до двенадцати независимых локальных компонентов и
открой **Переместить и повернуть…**. Для каждой строки доступны XYZ, углы по
осям проекта и центр поворота. Когда нужны ручки для углов, переключи вид на
**Кольца поворота**. Центр можно ввести, выбрать начало координат или центр
габаритов, либо указать реальную видимую вершину в сохранённом положении детали.
Выбор записывает координаты, не привязку к вершине. По умолчанию перенос центра
не меняет текущую позу.

Фиксация и отмена охватывают всю группу. Последняя фиксация редактируется
одним шагом. Проверка пересечений сравнивает только исходное и конечное
положения реальных тел, не траекторию. Сохранённые операции требуют .fcad v74,
в том числе в Undo/Redo. Здесь нет закрепления Pin, физических контактов
или решения системы соединений.

"""Translate shared controls, menus and toolbar captions."""
from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import isValid

from UI.main.ribbon_group import RibbonCommandMenu, RibbonGroup


_RU = {
    'Circular chord length needs a closed rim between a cylinder and its transverse plane.':
        'Для длины хорды нужна замкнутая круговая кромка между цилиндром и поперечной плоскостью.',
    'Circular chord length needs a matching coaxial cylinder and a radius smaller than the rim.':
        'Круговая кромка должна быть соосна цилиндру, а радиус скругления должен быть меньше радиуса кромки.',
    'Contact Settings…': 'Настройки контактов…',
    'Contact Settings': 'Настройки контактов',
    'Contact stops apply to straight translations of independent components with one rectangular box, including rotated boxes. Saving does not change positions already captured.':
        'Контакты ограничивают прямолинейное перемещение независимых компонентов из одного прямоугольного блока, в том числе повёрнутых. Сохранённые положения не меняются.',
    'Disable Contacts': 'Отключить контакты',
    'Enable Contact Sets': 'Включить наборы контактов',
    'Enable All Eligible Contacts': 'Включить все поддерживаемые контакты',
    'Contact mode': 'Режим контактов',
    'Saved sets': 'Сохранённые наборы',
    'New set name': 'Имя нового набора',
    'Eligible components': 'Поддерживаемые компоненты',
    'New Contact Set': 'Добавить набор контактов',
    'Remove Set': 'Удалить набор',
    'The assembly changed. Reopen Contact Settings.': 'Сборка изменилась. Снова откройте настройки контактов.',
    'Create a contact set using only available box components.': 'Создайте набор контактов из доступных прямоугольных блоков.',
    'All Eligible Contacts needs 2 to 24 certified box components.': 'Для всех поддерживаемых контактов нужно от 2 до 24 прямоугольных блоков.',
    'Contact settings saved for future translations.': 'Настройки контактов сохранены для следующих перемещений.',
    'All Eligible Contacts only supports translating components with one rectangular box.':
        'Режим всех контактов поддерживает только перемещение компонентов из одного прямоугольного блока.',
    'A contact-set component is missing or is no longer a single rectangular box.':
        'Компонент из набора контактов отсутствует или больше не является одним прямоугольным блоком.',
    'Rigid Group': 'Жёсткая группа',
    'Rigid Group…': 'Жёсткая группа…',
    'Include Child Components': 'Включить дочерние компоненты',
    'Include all descendants. If unchecked, only directly owned bodies and children grounded to the parent are included.':
        'Включает всех потомков. Если выключить, в группу попадут только собственные тела компонентов и потомки, закреплённые относительно родителя.',
    'Choose one stationary frame and 2–8 moving frames. Each component needs a Joint Origin with Body-Attached X. Current poses will not change.':
        'Выберите одну неподвижную и 2–8 подвижных систем координат. У каждого компонента должно быть начало соединения с осью X, привязанной к телу. Положение компонентов не изменится.',
    'Choose stationary component frame…': 'Выберите неподвижную систему координат…',
    'Stationary frame': 'Неподвижная система координат',
    'Moving frames (one per component)': 'Подвижные системы координат (по одной на компонент)',
    'Choose one stationary frame and 2–8 moving frames from distinct components.':
        'Выберите одну неподвижную и 2–8 подвижных систем координат у разных компонентов.',
    'Moving components: {moving}. Included child components: {children}. Current poses will not change.':
        'Подвижных компонентов: {moving}. Включено дочерних: {children}. Положение компонентов не изменится.',
    'Rigid Group saved without changing the current solid poses.':
        'Жёсткая группа сохранена. Положение тел не изменилось.',
    'Open a parametric solid model with three component-owned Joint Origins.':
        'Откройте параметрическую модель с началами соединений у трёх компонентов.',
    'A Rigid Group cannot share a Timeline with any other assembly joint or group.':
        'В этой истории уже есть соединение или жёсткая группа. Добавить ещё одну группу нельзя.',

    'Local Versions': 'Локальные версии',
    'Save Named Version…': 'Сохранить именованную версию…',
    'Open Named Version…': 'Открыть именованную версию…',
    'Promote Local Version…': 'Сделать локальную версию текущей…',
    'Promote Version': 'Сделать текущей',
    'Choose the version to make current:': 'Выберите версию, которую нужно сделать текущей:',
    'Replace the current saved project with this exact version?': 'Заменить сохранённый проект этой версией?',
    'The current saved bytes will be kept as a new named version first.':
        'Перед заменой текущий файл будет сохранён как отдельная именованная версия.',
    'Project, selected version, and backup:': 'Проект, выбранная версия и резервная копия:',
    'Promoted {version}; previous project kept as {backup}.':
        'Версия «{version}» становится текущей. Предыдущий проект сохранён как «{backup}».',
    'Version saved, but the tab could not reload. Close without saving and reopen the project.':
        'Версия сохранена, но вкладку не удалось обновить. Закройте её без сохранения и откройте проект заново.',
    'Version name:': 'Название версии:',
    'Open a version in a new unsaved tab:': 'Открыть версию в новой несохранённой вкладке:',
    'Save and finish the project before using Named Versions.':
        'Сохраните проект и завершите редактирование перед работой с именованными версиями.',
    'Save the project as a native FluentCAD file first.': 'Сначала сохраните проект в формате FluentCAD.',
    'This project has no local named versions.': 'У проекта нет локальных именованных версий.',
    'This project has too many local named versions.': 'У проекта слишком много локальных именованных версий.',
    'Choose a valid local version name.': 'Укажите допустимое имя локальной версии.',
    'A local version with this name already exists.': 'Локальная версия с таким именем уже существует.',
    'The local project is empty or too large for a named version.': 'Проект пуст или слишком велик для именованной версии.',
    'Named versions require a regular local project folder.': 'Для именованных версий нужна обычная локальная папка.',
    'The project or version changed; reopen Named Versions.': 'Проект или версия изменились. Откройте список заново.',
    'Saved local version: {name}': 'Сохранена локальная версия: {name}',
    'Opened local version as a separate copy: {name}': 'Локальная версия открыта как отдельная копия: {name}',
    'Open FluentCAD Package…': 'Открыть пакет FluentCAD…',
    'Export FluentCAD Package…': 'Экспортировать пакет FluentCAD…',
    'Package documents': 'Файлы в пакете',
    'FluentCAD package (*.fcadpack)': 'Пакет FluentCAD (*.fcadpack)',
    'Choose pinned revision {name} ({digest})': 'Выберите закреплённую версию {name} ({digest})',
    'Save the current project before creating a portable package.': 'Сохраните проект перед созданием переносимого пакета.',
    'Package the saved project and these exact linked revisions?': 'Добавить в пакет сохранённый проект и указанные версии связанных файлов?',
    'The package keeps the native Timeline and does not overwrite any file.': 'Пакет сохраняет историю операций и не перезаписывает файлы.',
    'Export Package': 'Экспортировать пакет',
    'FluentCAD package saved: {name}': 'Пакет FluentCAD сохранён: {name}',
    'The package file already exists. Choose a new filename.': 'Файл пакета уже существует. Укажите другое имя.',
    'Choose extraction folder': 'Выберите папку для распаковки',
    'Extract and open this FluentCAD project?': 'Распаковать и открыть этот проект FluentCAD?',
    'Files go into a new folder. Linked revisions are kept separately in Sources.': 'Файлы будут распакованы в новую папку. Версии связанных файлов сохранятся отдельно в Sources.',
    'Extract and Open': 'Распаковать и открыть',
    'Opened packaged project: {name}': 'Открыт проект из пакета: {name}',
    'Package extracted; the project could not be opened automatically.': 'Пакет распакован, но проект не удалось открыть автоматически.',
    'The target folder changed. Review the package again.': 'Папка назначения изменилась. Проверьте пакет ещё раз.',
    'The FluentCAD package is empty or too large.': 'Пакет FluentCAD пуст или слишком велик.',

    'The height is measured from the chosen stock face to the end of a 90° flange.': 'Высота измеряется от выбранной грани листа до конца отбортовки 90°.',
    'The square end of the flange must sit on the selected plane.': 'Торец отбортовки должен целиком лежать на выбранной плоскости.',
    'Height from inside face': 'Высота от внутренней грани',
    'Height from outside face': 'Высота от наружной грани',
    'Flange height': 'Высота отбортовки',
    'Face-based height requires one 90° Edge Flange without bend-end relief.': 'Высота от грани доступна для сгиба 90° без разгрузочных вырезов.',
    'Use positive thickness and radius for face-based height.': 'Укажите положительные толщину и радиус.',
    'Flange height must leave a positive straight leg after the bend.': 'Высота должна оставлять прямой участок после сгиба.',
    'Up to Plane': 'До плоскости',
    'Flange end plane': 'Плоскость конца отбортовки',
    'Select a construction plane': 'Выберите вспомогательную плоскость',
    'Choose an earlier construction plane for the flange end.': 'Выберите вспомогательную плоскость из более раннего шага.',
    'Up to Plane requires one ordinary bend without bend-end relief.': 'Режим «До плоскости» доступен для одного сгиба без разгрузочных вырезов.',
    'Use positive thickness and radius, and a bend angle from 1 to 175°.': 'Укажите положительные толщину и радиус и угол сгиба от 1 до 175°.',
    'The target plane must be perpendicular to the straight flange direction.': 'Плоскость должна быть перпендикулярна направлению прямой части отбортовки.',
    'The target plane must lie ahead of the bend within the supported flange length.': 'Плоскость должна находиться за сгибом, в пределах допустимой длины отбортовки.',
    'The flange target plane is suppressed or blocked.': 'Плоскость конца отбортовки подавлена или недоступна.',
    'Hide all inactive features': 'Скрыть операции неактивных компонентов',
    'Component Color Swatch': 'Цветные метки компонентов',
    'Keep the active component, shared steps and unresolved history visible.':
        'Показывать активный компонент, общие и неразрешённые операции.',
    'Show the same component colors in the Browser and Timeline.':
        'Показывать одинаковые метки компонентов в дереве и на Timeline.',
    'Components: {names}': 'Компоненты: {names}',
    'This group contains steps that need attention.': 'В группе есть шаги, требующие внимания.',
    'Search by name, operation, component or step number': 'Поиск по названию, команде, компоненту или номеру',
    'Exclude filtered components': 'Исключить скрытые компоненты',
    'Hidden by the active component filter. Show in Timeline will reveal this step.':
        'Шаг скрыт фильтром активного компонента. Его можно показать на Timeline.',


    'Emboss': 'Рельеф', 'Deboss': 'Углубление', 'Edit Emboss': 'Редактировать рельеф',
    'Effect': 'Эффект', 'Sketch Profiles': 'Профили эскиза', 'Support faces': 'Опорные грани',
    'Flip Normal': 'Развернуть нормаль', 'Horizontal Distance': 'Горизонтальное смещение',
    'Vertical Distance': 'Вертикальное смещение', 'Rotation Angle': 'Угол поворота',
    'Profile {number} · {area:.3g} mm²': 'Профиль {number} · {area:.3g} мм²',
    'Connect adjacent coplanar faces or cylindrical faces of the same radius and axis.':
        'Включить соседние грани на одной плоскости или цилиндре с общей осью и радиусом.',
    'Choose a visible planar or cylindrical face.': 'Выберите видимую плоскую или цилиндрическую грань.',
    'Create a parametric body and a closed sketch profile before using Emboss.':
        'Сначала создайте параметрическое тело и замкнутый профиль эскиза.',
    'Create a closed sketch profile before using Emboss.': 'Сначала создайте замкнутый профиль эскиза.',
    'Choose one or more closed sketch profiles.': 'Выберите один или несколько замкнутых профилей эскиза.',
    'Activate Root and finish the active operation before using Emboss.':
        'Активируйте корневой компонент и завершите текущую команду.',
    'The entire profile, including holes, must fit on the reviewed support.':
        'Весь профиль с отверстиями должен помещаться на выбранных гранях.',
    'The recess would break through the selected body.': 'Углубление прорежет выбранное тело насквозь.',
    'The relief would touch another profile or an unrelated body.':
        'Рельеф заденет другой профиль или соседнее тело.',

    'Mirror selected objects': 'Отразить выбранные объекты',
    'Edit Mirror': 'Редактировать отражение',
    'Operations to Mirror': 'Операции для отражения',
    'Faces to Mirror': 'Грани для отражения',
    'Bodies to Mirror': 'Тела для отражения',
    'New Body': 'Новое тело', 'Join': 'Объединить', 'Mirror Plane': 'Плоскость отражения',
    'Plane Offset': 'Смещение плоскости',
    'Choose a planar face, construction plane or origin plane.':
        'Выберите плоскую грань, вспомогательную плоскость или плоскость начала координат.',
    'A mirror seed or plane is suppressed or blocked.':
        'Исходный объект или плоскость отражения отключены либо недоступны.',
    'The source is no longer selected in the construction mirror.':
        'Исходный объект больше не выбран для отражения.',
    'Activate Root and finish the active operation before using Mirror.':
        'Активируйте корневой компонент и завершите текущую команду перед отражением.',
    'Create a parametric solid or construction object before using Mirror.':
        'Сначала создайте параметрическое тело или вспомогательный объект.',

    'Construction Pattern': 'Массив вспомогательной геометрии',
    'Edit Construction Pattern': 'Редактировать массив вспомогательной геометрии',
    'Downstream steps blocked by unavailable copies: {count}.':
        'Недоступные копии заблокируют последующие операции: {count}.',
    'Construction objects': 'Вспомогательные объекты',
    'Layout': 'Расположение', 'Pick edge': 'Указать ребро', 'Selected edge': 'Выбранное ребро',
    'Every pattern seed must be a live construction plane, axis or point.':
        'Выберите действующие вспомогательные плоскости, оси или точки.',
    'Choose one or more distinct construction objects.':
        'Выберите один или несколько вспомогательных объектов.',
    'Pattern directions must use edges from the same timeline state.':
        'Выберите рёбра направлений из одного состояния истории.',

    'Create a construction plane, axis or point first.': 'Сначала создайте вспомогательную плоскость, ось или точку.',
    'Create an available construction plane, axis or point first.':
        'Нужна хотя бы одна доступная вспомогательная плоскость, ось или точка.',
    'Follow the tangent of one straight sketch segment or circular arc.':
        'Ориентировать по касательной к прямому отрезку или круговой дуге эскиза.',
    'This construction instance is suppressed or no longer in the layout.':
        'Эта вспомогательная копия отключена или больше не входит в массив.',
    'A construction pattern source is suppressed or blocked.':
        'Исходный объект массива отключён или недоступен.',
    'Activate Root and finish the active operation before patterning construction objects.':
        'Активируйте корневой компонент и завершите текущую операцию перед созданием массива.',

    'File': 'Файл', 'Design': 'Модель', 'Solid': 'Тела', 'Sketch': 'Эскиз', 'Create': 'Создание',
    'Surface': 'Поверхность', 'Mesh': 'Сетка', 'Sheet Metal': 'Листовой металл',
    'Plastic': 'Пластик', 'Manage': 'Управление', 'Utilities': 'Инструменты',
    'More commands': 'Другие команды', 'Pin commands': 'Закрепить команды',
    'Pin {command}': 'Закрепить: {command}', 'Drag to reorder': 'Перетащите для перестановки',
    'Change Keyboard Shortcut…': 'Изменить горячую клавишу…',
    'Unpin from toolbar': 'Открепить от панели', 'Export': 'Экспорт',
    'Design Shortcuts': 'Команды модели', 'Sketch Shortcuts': 'Команды эскиза',
    'Surface Shortcuts': 'Команды поверхностей', 'Mesh Shortcuts': 'Команды сетки',
    'Sheet Metal Shortcuts': 'Команды листового металла', 'Plastic Shortcuts': 'Команды пластика',
    'Manage Shortcuts': 'Команды управления', 'Utilities Shortcuts': 'Инструменты модели',
    'Command shortcuts': 'Быстрый доступ к командам',
    'Pinned command shortcuts': 'Закреплённые команды',
    'Matching commands': 'Найденные команды', 'Unavailable': 'Недоступно',
    'Add to Shortcuts': 'Закрепить в быстром доступе',
    'Remove from Shortcuts': 'Убрать из быстрого доступа',
    'Right-click to remove from Shortcuts': 'Правая кнопка: убрать из быстрого доступа',
    'Search to add shortcuts': 'Найдите команду, чтобы закрепить её',
    'No matching commands': 'Команды не найдены', 'Enter to run': 'Enter: запустить',
    'Configure': 'Настроить', 'Insert': 'Вставить', 'Assemble': 'Сборка',
    'Prepare': 'Подготовить', 'Parts List': 'Список компонентов', 'Make': 'Сделать',
    'Save pattern in project': 'Сохранить развёртку в проекте',
    'Update saved pattern': 'Обновить сохранённую развёртку',
    'Flat pattern saved and linked to its bend.': 'Развёртка сохранена и связана с гибом.',
    'Flat Pattern': 'Развёртка', 'Flat Pattern Preview': 'Предпросмотр развёртки',
    'Include bend center line': 'Добавить осевую линию гиба', 'Include bend extent lines': 'Добавить границы гиба',
    'One supported bend. The folded model stays unchanged. DXF is written in millimeters.':
        'Один поддерживаемый гиб. Согнутая модель не меняется. DXF сохраняется в миллиметрах.',
    'Blank: {length} × {width} {unit} · Bend allowance: {allowance} {unit}':
        'Заготовка: {length} × {width} {unit} · Припуск на гиб: {allowance} {unit}',
    'Flat Pattern needs an active Edge Flange.': 'Для развёртки нужен активный отгиб кромки.',
    'Flat Pattern needs a valid Base Flange.': 'Для развёртки нужен корректный базовый фланец.',
    'The sheet changed. Reopen Flat Pattern to export the updated blank.':
        'Лист изменился. Откройте развёртку заново, чтобы экспортировать новую заготовку.',
    'Export Flat Pattern DXF': 'Экспорт развёртки в DXF', 'Replace the existing DXF file?': 'Заменить существующий DXF?',
    'Flat pattern exported in millimeters.': 'Развёртка экспортирована в миллиметрах.',
    'Edge Flange': 'Отгиб кромки', 'Outside edge': 'Наружная кромка',
    'Sketch X minimum': 'Сторона X− по эскизу', 'Sketch X maximum': 'Сторона X+ по эскизу',
    'Sketch Y minimum': 'Сторона Y− по эскизу', 'Sketch Y maximum': 'Сторона Y+ по эскизу',
    'Towards sketch normal': 'По нормали эскиза', 'Away from sketch normal': 'Против нормали эскиза',
    'Bend direction': 'Направление сгиба', 'Inside bend radius': 'Внутренний радиус сгиба',
    'Straight flange length': 'Длина прямого участка', 'Bend angle': 'Угол сгиба',
    'One full straight edge of a rectangular flat sheet. Straight length starts at the end of the bend.':
        'Одна целая прямая кромка прямоугольного листа. Длина прямого участка отсчитывается от конца сгиба.',
    'Edge Flange needs the active flat Base Flange as its source.': 'Сначала активируйте плоский базовый фланец.',
    'The flange touches another body; change the bend or its length.': 'Отгиб касается другого тела. Измените угол или длину.',
    'Edge Flange needs a rectangular Base Flange aligned to its sketch axes, without cutouts.':
        'Нужен прямоугольный базовый фланец без вырезов, выровненный по осям эскиза.',
    'Use positive radius and straight length, and a bend angle from 1 to 175°.':
        'Укажите положительный радиус и длину участка, угол от 1 до 175°.',
    'Edge Flange did not join the side as a single valid sheet.': 'Не удалось получить единое корректное листовое тело.',
    'Select one complete straight outside edge of the flat sheet.': 'Выберите одну полную прямую наружную кромку листа.',
    'Edge Flange updated the sheet.': 'Отгиб добавлен к листу.',
    'Base Flange': 'Базовый фланец', 'Screw Boss': 'Бобышка под винт',
    'Screw Boss…': 'Бобышка под винт…', 'Parts List…': 'Список компонентов…',
    'Check Model Geometry…': 'Проверить геометрию модели…',
    'Check Model Geometry': 'Проверить геометрию модели',
    'Tessellate Solid as Mesh': 'Разбиение тела на сетку', 'Tessellate Solid as Mesh…': 'Разбить тело на сетку…',
    'Create Mesh Section Sketch': 'Эскиз сечения сетки',
    'Create Mesh Section Sketch…': 'Создать эскиз сечения сетки…',
    'Preview': 'Предпросмотр', 'Section plane': 'Плоскость сечения', 'Mesh section preview': 'Предпросмотр сечения сетки',
    'Create independent construction lines. The source mesh stays unchanged.':
        'Создаётся отдельный эскиз со вспомогательными линиями. Исходная сетка не меняется.',
    '{count} section contours': 'Контуров сечения: {count}',
    'Choose a section plane and finite offset.': 'Выберите плоскость сечения и допустимое смещение.',
    'Mesh section plane ({plane})': 'Плоскость сечения сетки ({plane})',
    'Mesh section: {name}': 'Сечение сетки: {name}',
    'Computing mesh section…': 'Расчёт сечения сетки…',
    'Mesh section sketch added. The original mesh stayed unchanged.':
        'Эскиз сечения добавлен. Исходная сетка не изменилась.',
    'The model changed. No section sketch was created.': 'Модель изменилась. Эскиз сечения не создан.',
    'The section plane coincides with an open mesh edge. Move it slightly.': 'Плоскость сечения совпадает с граничным ребром сетки. Немного сместите её.',
    'The section plane coincides with a mesh face. Move it slightly.':
        'Плоскость совпадает с ребром или гранью сетки. Немного сдвиньте её.',
    'Move the section plane so it intersects the mesh.': 'Сдвиньте плоскость так, чтобы она пересекала сетку.',
    'The section exceeds 128 sketch segments. Try a simpler mesh.':
        'В сечении больше 128 отрезков. Попробуйте более простую сетку.',
    'The section exceeds the supported segment limit.': 'Слишком много отрезков сечения.',
    'Repair the mesh before extracting its section.': 'Исправьте сетку перед построением сечения.',
    'Activate the root component before creating a mesh section.':
        'Перед созданием сечения активируйте корневой компонент.',
    'Convert the snapshot to parametric mode before creating a mesh section.':
        'Перед созданием сечения переведите модель в параметрический режим.',
    'Convert Mesh': 'Преобразование сетки', 'Convert Mesh…': 'Преобразовать сетку…',
    'Convert Mesh: {name}': 'Преобразование сетки: {name}',
    'Create a faceted solid from {name}?': 'Создать гранёное тело из сетки «{name}»?',
    'Creates an independent base feature. One mesh triangle becomes one solid face. The original mesh stays unchanged.':
        'Создаётся независимая базовая операция. Каждый треугольник становится гранью тела. Исходная сетка не меняется.',
    'Finish the active command first.': 'Сначала завершите активную команду.',
    'Insert a mesh first.': 'Сначала вставьте сетку.',
    'Create a solid body first.': 'Сначала создайте твёрдое тело.',
    'Converting mesh to a solid…': 'Преобразование сетки в твёрдое тело…',
    'Faceted conversion supports 4–1200 triangles.': 'Поддерживаются сетки от 4 до 1200 треугольников.',
    'Faceted conversion requires a watertight mesh with consistent face orientation.':
        'Нужна замкнутая сетка с согласованной ориентацией граней.',
    'Faceted conversion requires one connected shell.': 'Нужна одна связная оболочка.',
    'Faceted conversion requires distinct, nondegenerate triangles.': 'Уберите повторяющиеся и вырожденные треугольники.',
    'Faceted conversion does not support nonmanifold vertices.': 'Исправьте неманифолдные вершины перед преобразованием.',
    'Faceted conversion does not support triangles below the CAD tolerance.':
        'Сетка содержит треугольники меньше точности CAD.',
    'The mesh does not enclose a positive volume.': 'Сетка не ограничивает положительный объём.',
    'Activate the root component before converting a mesh.': 'Перед преобразованием активируйте корневой компонент.',
    'The model changed. No solid was added.': 'Модель изменилась. Тело не добавлено.',
    'Faceted solid added. Hide the original under Mesh Bodies to inspect the solid.':
        'Гранёное тело добавлено. Чтобы его осмотреть, скройте оригинал в разделе «Полигональные тела».',
    'Tessellating solid…': 'Разбиение тела на сетку…', 'Tessellated mesh': 'Сетка из тела',
    'Creates an independent mesh without changing the solid or its history.':
        'Создаётся отдельная сетка. Твёрдое тело и его история не меняются.',
    'The model changed. No mesh was added.': 'Модель изменилась. Сетка не добавлена.',
    'Tessellated mesh added: {count} faces. Original solid kept.':
        'Сетка добавлена: {count} граней. Исходное тело сохранено.',
    'The selected solid did not produce a closed, consistent mesh.':
        'Из выбранного тела не получилась замкнутая корректная сетка.',
    'Combine Face Groups': 'Объединение групп граней', 'Combine Face Groups…': 'Объединить группы граней…',
    'Click groups on the mesh or select them in the list. The groups must share edges.':
        'Щёлкните по группам на сетке или выберите их в списке. У групп должны быть общие рёбра.',
    'Group {number} · {faces} faces': 'Группа {number} · граней: {faces}',
    'Select two or more groups connected by shared edges. Selected faces are highlighted in the model.':
        'Выберите две или больше групп с общими рёбрами. Выбранные грани подсвечиваются на модели.',
    'Generate at least two face groups first.': 'Сначала создайте хотя бы две группы граней.',
    'Combining mesh face groups…': 'Объединение групп граней…',
    'Select two or more valid face groups.': 'Выберите две или больше групп граней.',
    'Selected groups must share edges as one connected region.': 'Выбранные группы должны образовывать связную область по рёбрам.',
    'Delete Mesh Body': 'Удалить тело сетки', 'Delete Mesh Body…': 'Удалить тело сетки…',
    'Mesh body deleted.': 'Тело сетки удалено.',
    'This model has no body IDs. Applying creates a frozen base with stable IDs. '
    'The solid geometry and old history are retained. Undo restores the old model.':
        'У этой модели нет ID тел. Применение создаст фиксированную основу со стабильными ID. '
        'Геометрия и прежняя история сохранятся. Отмена вернёт прежнюю модель.',
    'The selected legacy bodies cannot be matched uniquely. Material was not assigned.':
        'Не удалось однозначно определить выбранные тела старой модели. Материал не назначен.',
    'Could not prepare a stable solid base for this model.': 'Не удалось создать фиксированную основу модели.',
    'Activate Root to assign materials to another component.':
        'Активируйте корневой компонент, чтобы назначить материал другому компоненту.',
    'Activate Root to assign materials outside the active component.':
        'Активируйте корневой компонент, чтобы назначить материал за пределами активного компонента.',
    'Finish the active edit before assigning a material.': 'Завершите редактирование перед назначением материала.',
    'Project to Surface': 'Проецировать на поверхность',
    'Intersection Curve': 'Кривая пересечения',
    'Project Component Origin…': 'Спроецировать начало координат компонента…',
    'Select a component origin (world XYZ, mm).': 'Выберите начало координат компонента (мировые XYZ, мм).',
    'No other independently placed component is available before this sketch.':
        'Перед этим эскизом нет другого независимо размещённого компонента.',
    'The selected component origin has changed.': 'Выбранное начало координат компонента изменилось.',
    'Relink Surface Projection': 'Восстановить связь проекции на поверхность',
    'Face Normal': 'По нормали грани', 'Along Vector': 'Вдоль вектора',
    'Closest Point': 'Ближайшая точка', 'Apply Intersection': 'Применить пересечение',
    'Apply Projection': 'Применить проекцию', 'Reselect Curve and Face': 'Выбрать кривую и грань заново',
    'Straight segment + planar, cylindrical or spherical face':
        'Прямой отрезок и плоская, цилиндрическая или сферическая грань',
    'Choose a replacement curve and face. The original projection mode is kept.':
        'Выберите новую кривую и грань. Режим проекции останется прежним.',
    'Select multiple target faces': 'Выбрать несколько граней',
    'Click faces on the same target to add or remove them. Apply saves all curves together.':
        'Щёлкайте по граням одного тела, чтобы добавить или убрать их. Все кривые сохраняются сразу.',
    'No earlier sketch has a compatible named source curve.':
        'В более ранних эскизах нет подходящей именованной кривой.',
    'No earlier solid has a supported target face.': 'У более ранних тел нет подходящей грани.',
    'Create Mesh Copies': 'Создание копий сетки',
    'Edit Mesh Face Groups': 'Изменение групп граней сетки',
    'Show Mesh Body': 'Показать тело сетки', 'Hide Mesh Body': 'Скрыть тело сетки',
    'The mesh collection changed; the operation was not applied.':
        'Набор тел сетки изменился. Операция не выполнена.',
    'Generate Face Groups': 'Создание групп граней', 'Generate Face Groups…': 'Создать группы граней…',
    'Clear Face Groups': 'Убрать группы граней', 'Grouping mesh faces…': 'Группировка граней…',
    'Maximum angle between adjacent faces (°)': 'Максимальный угол между соседними гранями (°)',
    'Choose a face group angle from 0 to 180°.': 'Укажите угол группировки от 0 до 180°.',
    'Repair degenerate triangles before generating face groups.': 'Перед группировкой исправьте вырожденные треугольники.',
    'The face groups are unchanged.': 'Группы граней не изменились.',
    'The mesh collection changed. No groups were changed.': 'Набор сеток изменился. Группы не изменены.',
    'Face groups: {count}. Mesh geometry unchanged.': 'Групп граней: {count}. Геометрия сетки не изменилась.',
    'Plane Cut as Copy': 'Разрез сетки плоскостью', 'Plane Cut as Copy…': 'Разрезать сетку плоскостью…',
    'Split into two copies': 'Разделить на две копии', 'Keep positive side': 'Оставить положительную сторону',
    'Keep negative side': 'Оставить отрицательную сторону', 'Cut mode': 'Режим разреза',
    'Selected planar face': 'Выбранная плоская грань',
    'Resize': 'Размер отображения', 'Extended': 'На весь вид',
    'User Coordinate System': 'Пользовательская система координат',
    'Edit User Coordinate System': 'Изменить систему координат',
    'Create Local X/Y/Z Axes': 'Создать локальные оси X/Y/Z',
    'World Origin': 'Начало мировой системы координат',
    'Snap Point': 'Точка привязки', 'Automatic alignment': 'Автоматическое направление',
    'X Axis Alignment': 'Направление X', 'Z Axis Alignment': 'Направление Z',
    'Pick Alignment in Canvas': 'Выбрать направление на холсте',
    'Selected axis alignment': 'Выбранное направление', 'Saved axis alignment': 'Сохранённое направление',
    'Picked axis alignment': 'Указанное направление', 'Angle {axis}': 'Угол {axis}', 'Offset {axis}': 'Смещение {axis}',
    'Click an earlier straight edge, face or construction datum.':
        'Щёлкните по прямому ребру, грани или вспомогательной геометрии.',
    'Edit Tangent Plane': 'Изменить касательную плоскость',
    'Through Point': 'Через точку', 'Support face': 'Опорная грань',
    'Pick Tangent Face': 'Выбрать грань касания', 'Tangent reference point': 'Опорная точка касания',
    'Tangent branch': 'Ветвь касания', 'Positive branch': 'Положительная ветвь', 'Negative branch': 'Отрицательная ветвь',
    'No selected support': 'Опора не выбрана', 'Click one cylindrical or conical face.':
        'Щёлкните по цилиндрической или конической грани.',
    'Orbit so the rotation is visible, or enter the angle.': 'Поверните вид для перетаскивания или введите угол.',
    'Edit Plane at Angle': 'Изменить плоскость под углом',
    'Rotation Axis': 'Ось вращения', 'Select a rotation axis…': 'Выберите ось вращения…',
    'Automatic orientation': 'Автоматическая ориентация', 'Pick Axis in Canvas': 'Выбрать ось на холсте',
    'Saved rotation axis': 'Сохранённая ось вращения', 'Selected rotation axis': 'Выбранная ось вращения',
    'Picked rotation axis': 'Указанная ось вращения',
    'Click a straight model edge, sketch line or construction axis.':
        'Щёлкните по прямому ребру, линии эскиза или вспомогательной оси.',
    'Offset Plane': 'Плоскость со смещением', 'Edit Offset Plane': 'Изменить смещение плоскости',
    'Base plane': 'Исходная плоскость', 'To Object': 'До объекта', 'Offset along path': 'Смещение вдоль траектории',
    'Offset reference point': 'Опорная точка смещения', 'Select a point…': 'Выберите точку…',
    'Pick Plane in Canvas': 'Выбрать плоскость на холсте', 'Pick Point in Canvas': 'Выбрать точку на холсте',
    'Saved base plane': 'Сохранённая исходная плоскость', 'Saved reference point': 'Сохранённая опорная точка',
    'Selected base plane': 'Выбранная исходная плоскость', 'Selected reference point': 'Выбранная опорная точка',
    'Picked planar support': 'Указанная плоская опора', 'Picked reference point': 'Указанная опорная точка',
    'Click a planar face or guide plane.': 'Щёлкните по плоской грани или вспомогательной плоскости.',
    'Click a visible named point or model vertex.': 'Щёлкните по видимой именованной точке или вершине тела.',
    'Orbit to see the normal handle or enter the distance.':
        'Поверните вид, чтобы тянуть ручку вдоль нормали, или введите расстояние.',
    'Cut plane': 'Плоскость разреза', 'Offset along normal': 'Смещение по нормали',
    'Choose a valid construction plane for the cut.': 'Выберите корректную рабочую плоскость для разреза.',
    'The mesh or construction plane changed. No copy was created.':
        'Сетка или рабочая плоскость изменилась. Копия не создана.',
    'Offset from origin': 'Смещение от начала координат', 'Cutting mesh…': 'Разрез сетки…',
    'Fill Type': 'Тип заполнения', 'No fill': 'Не закрывать', 'Close cut contours': 'Закрыть контуры',
    'Fill closes simple cut contours on a closed mesh. The original stays unchanged.':
        'Заполнение закрывает простые контуры разреза замкнутой сетки. Исходная сетка не изменится.',
    'Fill needs simple cut contours without crossings or touching loops.':
        'Нужны контуры без пересечений и касаний.',
    'Only edges on the cut plane can be filled.': 'Можно закрыть только кромки на плоскости разреза.',
    'The filled cut could not be verified as closed.': 'Не удалось получить замкнутый разрез.',
    'The cut has too many contour edges to fill.': 'Слишком много рёбер контура для заполнения.',
    'The cut has too many contours to fill.': 'Слишком много контуров для заполнения.',
    'Fill needs a closed source mesh.': 'Для закрытия разреза исходная сетка должна быть замкнутой.',
    'Fill needs one simple convex cut loop.': 'Для закрытия нужен один простой выпуклый контур разреза.',
    'Positive side': 'Положительная сторона', 'Negative side': 'Отрицательная сторона',
    'The cut stays open. The original mesh is not changed.': 'Разрез остаётся открытым. Исходная сетка не изменится.',
    'Use a plane that crosses the mesh.': 'Выберите плоскость, пересекающую сетку.',
    'Repair the mesh before cutting it.': 'Исправьте сетку перед разрезом.',
    'The plane is on a triangle face. Move it slightly and try again.': 'Плоскость совпадает с гранью. Немного сместите её.',
    'The cut produced invalid geometry. No mesh was added.': 'Результат разреза некорректен. Сетка не добавлена.',
    'Plane cut created {count} mesh copies. Original kept.': 'Копий после разреза: {count}. Исходная сетка сохранена.',
    'Adaptive Remesh as Copy…': 'Адаптивное разбиение сетки с копированием…',
    'Remesh scope': 'Область разбиения', 'Whole mesh': 'Вся сетка', 'One face group': 'Одна группа граней',
    'Face group number': 'Номер группы граней', 'Maximum edge length': 'Максимальная длина ребра',
    'Splits long edges without smoothing. Shared edges stay joined, and the original mesh is kept.':
        'Длинные рёбра делятся без сглаживания. Общие рёбра остаются соединёнными, исходная сетка сохраняется.',
    'Show a mesh with fewer than 50,000 triangles for Adaptive Remesh.':
        'Покажите сетку с числом треугольников меньше 50 000.',
    'Remeshing…': 'Разбиение сетки…', 'Remeshed copy': 'Сетка после разбиения',
    'Remeshed copy added. The original mesh was not changed.': 'Копия добавлена. Исходная сетка не изменилась.',
    'The reduced copy does not retain face groups.': 'В упрощённой копии группы граней не сохраняются.',
    'Limit surface deviation': 'Ограничить отклонение поверхности',
    'Surface deviation certification supports up to 25,000 triangles per mesh.':
        'Проверка отклонения поддерживает до 25 000 треугольников на сетку.',
    'Close without new cap vertices': 'Закрыть срез без новых вершин крышки',
    'Reduce Mesh as Copy': 'Упрощение сетки с копированием', 'Reduce Mesh as Copy…': 'Упростить сетку с копированием…',
    'Proportion': 'Доля', 'Face Count': 'Число граней', 'Original faces': 'Граней в оригинале',
    'Reducing mesh…': 'Упрощение сетки…',
    'Reduction target': 'Цель упрощения', 'Reduced copy': 'Упрощённая копия',
    'The copy may need more faces than requested to keep its topology and boundary. The original stays unchanged.':
        'Для сохранения топологии и границ в копии может остаться больше граней, чем указано. Оригинал не изменится.',
    'Select exactly one mesh in the Browser.': 'Выберите ровно одну сетку в дереве проекта.',
    'A mesh needs more than four faces to reduce.': 'Для упрощения нужно больше четырёх граней.',
    'Repair the mesh before reducing it.': 'Исправьте сетку перед упрощением.',
    'No safe reduction was found. The original mesh was kept.': 'Безопасно упростить сетку не удалось. Оригинал сохранён.',
    'Reduction changed the open boundary or created invalid triangles.': 'Упрощение изменило контур или создало некорректные треугольники.',
    'Reduced mesh: {before} → {after} faces. Original kept.': 'Сетка упрощена: {before} → {after} граней. Оригинал сохранён.',
    'Mesh Properties…': 'Свойства сетки…', 'Repair Mesh as Copy…': 'Исправить сетку в копии…',
    'Move Mesh as Copy…': 'Переместить сетку с копированием…',
    'Export Mesh Body as OBJ…': 'Экспорт сетки в OBJ…',
    'Export Solid Bodies as STL / 3MF…': 'Экспорт тел в STL / 3MF…',
    'DESIGN': 'МОДЕЛЬ', 'Pin to Toolbar': 'Закрепить на панели',
    'Modify': 'Изменение', 'Construct': 'Построения', 'Inspect': 'Проверка', 'Select': 'Выделение',
    'View': 'Вид', 'Timeline': 'История', 'More': 'Ещё', 'All commands': 'Все команды',
    'Local Projects': 'Локальные проекты', 'Recent Projects': 'Недавние проекты',
    'Find a local project': 'Поиск локального проекта', 'No recent projects': 'Нет недавних проектов',
    'No matching projects': 'Ничего не найдено', 'Pin project': 'Закрепить проект',
    'Unpin project': 'Открепить проект', 'Remove from recent projects': 'Убрать из недавних',
    'Browser': 'Дерево проекта', 'Project browser': 'Дерево проекта', 'Find in project': 'Поиск в проекте', 'New Project': 'Новый проект',
    'Open Project…': 'Открыть проект…', 'Save model': 'Сохранить', 'Save model as…': 'Сохранить как…',
    'Import Sketch DXF': 'Импорт эскиза DXF', 'XY at origin': 'XY в начале координат',
    'Placement plane': 'Плоскость вставки', 'From DXF ({unit})': 'Из DXF ({unit})',
    'DXF source units': 'Исходные единицы DXF', 'DXF layers to import': 'Импортируемые слои DXF',
    'Rotation pivot': 'Центр вращения', 'Set Pivot…': 'Выбрать центр…',
    'Change Pivot…': 'Изменить центр…', 'Cancel pivot pick': 'Отменить выбор центра',
    'Pick a vertex on the original shape to set the pivot.': 'Выберите вершину исходной формы как центр вращения.',
    'Plane Names': 'Названия плоскостей',
    'Save Recovery Snapshot': 'Сохранить для восстановления',
    'Open model': 'Открыть', 'Recover model': 'Восстановить проект', 'Recover…': 'Восстановить…',
    'Preferences…': 'Настройки…', 'FluentCAD Preferences': 'Настройки FluentCAD',
    'Find a command': 'Поиск команды', 'Search commands': 'Поиск команд', 'Play': 'Воспроизвести',
    'Create or open a solid body first.': 'Сначала создайте или откройте твёрдое тело.',
    'Select a face or a sketch profile.': 'Выберите грань или профиль эскиза.',
    'Select a body by clicking one of its faces.': 'Щёлкните по грани нужного тела.',
    'Scroll to history marker': 'Перейти к маркеру истории',
    'Insert Sketch at Marker': 'Вставить эскиз у маркера', 'Planar Face…': 'Плоская грань…',
    'Select a planar face on the rolled-back body. Esc cancels face selection.':
        'Выберите плоскую грань тела на этом шаге. Esc отменяет выбор грани.',
    'Choose a planar face on the rolled-back body.': 'Выберите плоскую грань тела на этом шаге.',
    'Move at Marker…': 'Переместить у маркера…', 'Move at Marker': 'Перемещение у маркера',
    'Move the body at this history step. Later operations are rebuilt before applying.':
        'Переместите тело на этом шаге. Перед применением последующие операции будут пересчитаны.',
    'Move inserted. Later operations were rebuilt.': 'Перемещение вставлено. Последующие операции пересчитаны.',
    'Fillet at Marker…': 'Скруглить у маркера…', 'Fillet at Marker': 'Скругление у маркера',
    'Chamfer at Marker…': 'Снять фаску у маркера…', 'Chamfer at Marker': 'Фаска у маркера',
    'Select an edge on the rolled-back body.': 'Выберите ребро тела на этом шаге.',
    'One edge selected. Pick another edge to replace it.': 'Выбрано одно ребро. Можно заменить его другим.',
    'Fillet inserted. Later operations were rebuilt.': 'Скругление вставлено. Последующие операции пересчитаны.',
    'Playback speed': 'Скорость воспроизведения', 'Timeline position': 'Позиция в истории',
    'Pause': 'Пауза', 'Preview history': 'Просмотр истории', 'Return to model': 'Вернуться к модели',
    'Timeline Compute Time': 'Время пересчёта истории', 'Timeline Compute Time…': 'Время пересчёта истории…',
    'Cold rebuild: {elapsed:.1f} ms. Rendering and file I/O are excluded.':
        'Пересчёт с нуля: {elapsed:.1f} мс. Без отрисовки и работы с файлами.',
    'Step': 'Шаг', 'Feature': 'Операция', 'State': 'Состояние', 'Time (ms)': 'Время (мс)',
    'Computed': 'Рассчитано', 'Suppressed': 'Подавлено', 'Blocked': 'Заблокировано', 'Failed': 'Ошибка',
    'Copy timing report': 'Скопировать время пересчёта',
    'Convert to DM Feature': 'Преобразовать в прямое моделирование', 'Convert': 'Преобразовать',
    'Show in Timeline': 'Показать в истории',
    'Timeline Dependencies': 'Зависимости операций', 'Timeline Dependencies…': 'Зависимости операций…',
    'Timeline Feature': 'Операция истории', 'Relation': 'Связь',
    'Uses': 'Использует', 'Used By': 'Используется в',
    'Conversion blockers': 'Что мешает преобразованию', 'Later step': 'Последующий шаг',
    'Conversion cancelled: later timeline steps still reference geometry that would be replaced.':
        'Преобразование отменено: последующие шаги ссылаются на геометрию, которую оно заменило бы.',
    'Direct': 'Прямая', 'Indirect': 'Косвенная', 'None': 'Нет',

    'Find Feature in Timeline': 'Найти операцию в истории',
    'Find Feature in Timeline…': 'Найти операцию в истории…',
    'Search by name, operation or step number': 'Поиск по имени, типу операции или номеру',
    'Problems only': 'Только проблемы', 'Link warning': 'Проблема со ссылкой', 'Active': 'Активно',
    'Matching timeline features': 'Найденные операции истории',
    'Matching steps: {count}': 'Найдено операций: {count}',

    'Replace {count} timeline step(s) with a direct modeling base?':
        'Заменить операции истории ({count}) базой прямого моделирования?',
    'The solid at “{name}” will keep its geometry, but parameters of the replaced steps will no longer be editable. '
    '{later} later step(s) stay parametric. You can undo the conversion.':
        'Тело на шаге «{name}» сохранит форму, но параметры заменённых шагов больше нельзя будет редактировать. '
        'Последующие операции ({later}) останутся параметрическими. Преобразование можно отменить.',
    'Steps replaced:': 'Заменяемые шаги:',

    'Roll History Marker Here': 'Переместить маркер истории сюда', 'Return to current model': 'Вернуться к текущей модели',
    'Edit Profile Sketch': 'Редактировать эскиз профиля', 'Rename': 'Переименовать', 'Delete': 'Удалить',
    'Suppress Features': 'Подавить операции', 'Unsuppress Features': 'Восстановить операции',
    'Scroll timeline features': 'Прокрутить ленту операций',
    'Scroll timeline features without moving the history marker.': 'Прокрутить ленту, не перемещая маркер истории.',
    'Suppress': 'Подавить операцию', 'Unsuppress': 'Восстановить операцию',
    'Suppress Selected': 'Подавить выбранные операции', 'Unsuppress Selected': 'Восстановить выбранные операции',
    'Suppress Group': 'Подавить группу', 'Unsuppress Group': 'Восстановить группу',
    'Find in Browser': 'Найти в дереве', 'Find in Window': 'Найти в окне',
    'Create Selection Set': 'Создать набор выделения',
    'Geometry': 'Геометрия', 'Display': 'Отображение',
    '3D Sketch': '3D-эскиз', 'Drawing plane': 'Плоскость рисования', '3D View': 'Вид 3D',
    'Start 3D curve': 'Начать 3D-кривую', 'Add point': 'Добавить точку',
    'Finish curve': 'Завершить кривую', 'Remove curve': 'Удалить кривую', 'Set point': 'Изменить точку',
    'To Adjacent Faces': 'До соседних граней', 'To Selected Face': 'До выбранной грани',
    'Workspace': 'Пространство', 'Example Projects': 'Проекты Example',
    'No projects in Example': 'В Example пока нет проектов',
    'New Project…': 'Создать проект…', 'Rename Project…': 'Переименовать проект…',
    'Delete Project…': 'Удалить проект…',
    'Close the project before deleting it.': 'Перед удалением закройте проект.',
    'Show Home automatically': 'Показывать Home автоматически',
    'Sketch Palette': 'Палитра эскиза', 'Look at sketch plane': 'Взгляд на плоскость эскиза',
    'Finish sketch': 'Завершить эскиз', 'Finish Sketch': 'Завершить эскиз', 'Create Sketch': 'Создать эскиз',
    'Create sketch': 'Создать эскиз', 'Create Sketch on Face': 'Создать эскиз на грани',
    'Edit Sketch': 'Редактировать эскиз', 'New curve': 'Новая кривая', 'Line': 'Линия',
    'Circle': 'Окружность', 'Rectangle': 'Прямоугольник', 'Arc': 'Дуга',
    'Extrude': 'Выдавливание', 'Revolve': 'Вращение', 'Sweep': 'Вдоль траектории', 'Loft': 'Лофт',
    'Pipe': 'Труба', 'Edit Pipe': 'Редактировать трубу',
    'Edit Loft': 'Редактировать лофт', 'Select Planar Faces': 'Выбрать плоские грани',
    'Loft Component': 'Компонент лофта', 'Match Corners': 'Сопоставить углы',
    'Choose a corner': 'Выберите угол', 'Select a matching corner in each section.':
        'Выберите соответствующий угол в каждом сечении.',
    'Extend selected rail by tangency': 'Продлить выбранную направляющую по касательной',
    ' Affected bodies: {count}.': ' Затрагиваемых тел: {count}.',

    'Add Loft profile': 'Добавить сечение лофта', 'Closed': 'Замкнутый',
    'Pick a section to insert after the selected row.': 'Выберите сечение для вставки после текущей строки.',
    'Click a section to insert after the selected profile.': 'Щёлкните по сечению для вставки после выбранного.',
    'Close circular or elliptical sections around a ring without end caps.':
        'Замкнуть круглые или эллиптические сечения в кольцо без торцов.',
    'Tangent Edges': 'Касательные рёбра', 'Direction': 'Направление',
    'First direction': 'Направление в начале', 'Last direction': 'Направление в конце',
    'First point': 'Начальная точка', 'Last point': 'Конечная точка', 'No point': 'Без точки',
    'Pick Point': 'Выбрать точку', 'Cancel Pick': 'Отменить выбор', 'Point Tangent': 'Касательная к точке',
    'Takeoff Angle from the section plane. 90° leaves the plane normally.':
        'Угол выхода к плоскости сечения. При 90° выход перпендикулярен плоскости.',
    'Takeoff Weight': 'Вес направления', 'Tangency Weight': 'Вес касательности',
    'Tangency Weight for the G1/G2 support.': 'Вес касательности для опоры G1/G2.',
    'Click one of the marked named points.': 'Щёлкните по одной из отмеченных точек.',
    'Several points coincide here. Choose the intended name in the list.':
        'Здесь совпадают несколько точек. Выберите нужную по имени в списке.',

    'Edit Sweep': 'Редактировать операцию вдоль траектории',
    'Select Planar Face': 'Выбрать плоскую грань', 'Select Solid Edge': 'Выбрать ребро тела',
    'Extend Path Tangents': 'Продлить путь по касательной',
    'Cancel face selection': 'Отменить выбор грани', 'Cancel edge selection': 'Отменить выбор ребра',
    'Profile Scaling': 'Масштабирование профиля', 'Objects To Cut': 'Тела для выреза',
    'All bodies (legacy)': 'Все тела (режим совместимости)',
    'Auto-select visible bodies': 'Автовыбор видимых тел',
    'Keep previously selected bodies': 'Сохранить прежние тела',
    'Preview Analysis': 'Анализ предпросмотра', 'Isocurves': 'Изокривые',
    'Zebra stripes are shown only on the preview.': 'Полосы зебры показаны только на предпросмотре.',
    'Curvature is sampled from the native surfaces, not from mesh angles.':
        'Кривизна вычисляется по поверхностям модели, а не по углам сетки.',
    'No reliable CAD curvature samples are available on this preview.':
        'Для этого предпросмотра нет надёжных данных о кривизне.',
    'Click a rectangular face or a complete cylindrical side of the preview.':
        'Щёлкните по прямоугольной грани или полной цилиндрической стенке.',
    'Constant U in blue and constant V in orange.': 'Линии U синие, линии V оранжевые.',

    'Path type': 'Тип траектории', 'Path sketch': 'Эскиз траектории',
    'Select a sketch': 'Выберите эскиз', 'Solid edge': 'Ребро тела',
    'Use whole sketch': 'Весь эскиз', 'Extend tangents': 'Продлить по касательной',
    'Hollow': 'Полая', 'Section size': 'Размер сечения', 'Section thickness': 'Толщина стенки',
    'Affected bodies': 'Затрагиваемые тела', 'Pipe Component': 'Компонент трубы',
    'Circular section': 'Круглое', 'Square section': 'Квадратное', 'Triangular section': 'Треугольное',
    'Reverse pipe direction': 'Обратить направление',
    'Enter a percentage or drag the gold endpoint on the path.':
        'Введите процент или потяните золотую ручку вдоль траектории.',
    'Drag along the path. Release to update the solid preview.':
        'Потяните вдоль траектории. Отпустите, чтобы обновить предпросмотр.',
    'Click one open straight, circular or elliptical edge of the solid.':
        'Щёлкните по прямому, круговому или эллиптическому открытому ребру тела.',
    'Choose a sketch and select its connected segments, or use the whole sketch.':
        'Выберите связанные сегменты эскиза или используйте весь эскиз.',
    '{count} path segment(s). Click OK to apply the pipe.':
        'Сегментов траектории: {count}. Нажмите ОК, чтобы построить трубу.',
    'Create an open sketch path or select an open edge of a solid first.':
        'Сначала создайте траекторию в эскизе или выберите незамкнутое ребро тела.',
    'Finish the parametric sketch or active operation before using Pipe.':
        'Завершите эскиз или текущую операцию перед построением трубы.',

    'Fillet': 'Скругление', 'Chamfer': 'Фаска', 'Hole': 'Отверстие', 'Thread': 'Резьба', 'Shell': 'Оболочка',
    'Draft': 'Уклон', 'Combine': 'Объединить', 'Press Pull': 'Нажать / вытянуть', 'Offset Face': 'Смещение грани',
    'Trim': 'Обрезать', 'Extend': 'Удлинить', 'Offset': 'Смещение', 'Mirror': 'Отразить',
    'One body': 'Одно тело', 'All bodies': 'Все тела', 'Create Copy': 'Создать копию',
    'Selected bodies': 'Выбранные тела', 'Select bodies': 'Выбрать тела',
    'Done selecting': 'Завершить выбор', 'Done selecting ({count})': 'Завершить выбор ({count})',
    'Body {body} · Change': 'Тело {body} · Изменить',
    '{count} bodies selected · Change': 'Выбрано тел: {count} · Изменить',
    'Click bodies to add or remove them; click Done selecting when finished.':
        'Нажимайте на тела для добавления или снятия выбора, затем завершите выбор.',
    'Click one body, or use Select bodies for multiple.':
        'Нажмите на тело или выберите «Выбрать тела» для нескольких тел.',
    'Align needs a moving body and a separate stationary body.':
        'Для совмещения нужны перемещаемое и отдельное неподвижное тело.',
    'Align': 'Совместить', 'Source Face': 'Исходная грань', 'Destination Face': 'Целевая грань',
    'Flip': 'Развернуть', 'Click planar face…': 'Щёлкните плоскую грань…',
    'Face selected · Change': 'Грань выбрана · Изменить', 'Select planar face': 'Выбрать плоскую грань',
    'Align requires planar faces.': 'Для совмещения нужны плоские грани.',
    'Select a planar face on a selected body.': 'Выберите плоскую грань на перемещаемом теле.',
    'Select a planar face on a stationary body.': 'Выберите плоскую грань на неподвижном теле.',
    'Select a planar source face.': 'Выберите исходную плоскую грань.',
    'Select a planar destination face.': 'Выберите целевую плоскую грань.',
    'Point both face normals in the same direction.': 'Направить обе нормали в одну сторону.',
    'Edit Align': 'Изменить совмещение', 'Coordinate systems': 'Системы координат',
    'Solid vertices': 'Вершины тела', 'Circular rims': 'Круговые кромки',
    'Destination reference': 'Целевая опора', 'Moving bodies': 'Перемещаемые тела',
    'Source frame': 'Исходная система координат', 'World frame': 'Мировая система координат',
    'Choose a named coordinate system': 'Выберите именованную систему координат',
    'Choose destination frame': 'Выберите целевую систему координат',
    'Choose two different coordinate systems, with a named source frame.':
        'Выберите две разные системы координат. Исходная должна быть именованной.',
    'Select source and destination coordinate systems.': 'Выберите исходную и целевую системы координат.',
    'Pick geometry on a stationary body': 'Выбрать геометрию на неподвижном теле',
    'Choose the same geometry type on the moving and stationary bodies.':
        'Выберите геометрию одного типа на перемещаемом и неподвижном телах.',
    'Unavailable construction object': 'Опорный объект недоступен',
    'Select exact source and destination geometry.': 'Выберите точную исходную и целевую геометрию.',
    'The selected references are already aligned.': 'Выбранные опоры уже совмещены.',
    'Angle: {degrees}°': 'Угол: {degrees}°',
    'Click to rotate another 90° about the aligned direction.':
        'Каждое нажатие поворачивает тело ещё на 90° вокруг оси совмещения.',
    'Source Vertex': 'Исходная вершина', 'Destination Vertex': 'Целевая вершина',
    'Source Rim': 'Исходная круговая кромка', 'Destination Rim': 'Целевая круговая кромка',
    'Click circular rim…': 'Щёлкните круговую кромку…',
    'Select circular rim': 'Выбрать круговую кромку',
    'Rim selected · Change': 'Круговая кромка выбрана · Изменить',
    'Point both planar rim normals in the same direction.': 'Направить обе нормали кромок в одну сторону.',
    'Flip the destination frame by 180° about its local X axis.':
        'Развернуть целевую систему координат на 180° вокруг её локальной оси X.',
    'Click solid vertex…': 'Щёлкните вершину тела…', 'Select solid vertex': 'Выбрать вершину тела',
    'Select a solid vertex on a selected body.': 'Выберите вершину на перемещаемом теле.',
    'Select a solid vertex on a stationary body.': 'Выберите вершину на неподвижном теле.',
    'Select a circular rim on a selected body.': 'Выберите круговую кромку на перемещаемом теле.',
    'Select a circular rim on a stationary body.': 'Выберите круговую кромку на неподвижном теле.',
    'Select a complete circular rim, not an arc or ellipse.': 'Выберите полную окружность, а не дугу или эллипс.',
    'Circular rim needs one unambiguous planar side.': 'У круговой кромки должна быть одна однозначная плоская опора.',
    'Align geometry': 'Геометрия совмещения', 'Planar faces': 'Плоские грани', 'Straight edges': 'Прямые рёбра',
    'Source Edge': 'Исходное ребро', 'Destination Edge': 'Целевое ребро',
    'Straight edges are aligned by their midpoints.': 'Прямые рёбра совмещаются по серединам.',
    'Reverse the direction of the destination edge.': 'Развернуть направление целевого ребра.',
    'Select a finite straight edge.': 'Выберите прямое ребро.',
    'Select a straight edge on a selected body.': 'Выберите прямое ребро на выбранном теле.',
    'Select a straight edge on a stationary body.': 'Выберите прямое ребро на неподвижном теле.',
    'The edges are already aligned.': 'Рёбра уже совмещены.',
    'The faces are already aligned.': 'Грани уже совмещены.',
    'Create or import a solid body first.': 'Сначала создайте или импортируйте тело.',
    'Target': 'Объект',
    'Translate': 'По осям',
    'Rotate': 'Поворот',
    'Move Type': 'Тип перемещения', 'Free Move': 'Свободное перемещение',
    'Point to Point': 'Из точки в точку', 'Point to Position': 'Из точки в координаты',
    'Source Point': 'Исходная точка', 'Destination Point': 'Целевая точка',
    'Destination X': 'Цель X', 'Destination Y': 'Цель Y', 'Destination Z': 'Цель Z',
    'Select vertex': 'Выбрать вершину', 'Click model vertex…': 'Щёлкните вершину модели…',
    'Vertex selected · Change': 'Вершина выбрана · Изменить',
    'Click a source vertex on a selected body.': 'Щёлкните исходную вершину выбранного тела.',
    'Click a destination vertex.': 'Щёлкните целевую вершину.',
    'Click an exact model vertex.': 'Щёлкните точно по вершине модели.',
    'Pick a source vertex on a selected body.': 'Выберите исходную вершину на перемещаемом теле.',
    'Pick a destination on a stationary body, or choose Create Copy.':
        'Выберите цель на неподвижном теле или включите создание копии.',
    'Select a source vertex.': 'Выберите исходную вершину.',
    'Select a destination vertex.': 'Выберите целевую вершину.',
    'The source and destination coincide.': 'Исходная и целевая точки совпадают.',
    'Uniform': 'Равномерно', 'Non Uniform': 'По осям', 'Scale Type': 'Тип масштаба',
    'New Component': 'Новый компонент', 'Active Component': 'Активный компонент', 'Component name': 'Имя компонента',
    'Objects To Cut': 'Тела для вырезания', 'Objects To Intersect': 'Тела для пересечения',
    'Start object': 'Объект начала',
    'Click a visible named construction plane or choose one from the list.':
        'Щёлкните видимую вспомогательную плоскость или выберите её из списка.',
    'Auto-Select': 'Автовыбор',
    'Keep original scope': 'Сохранить прежний набор',
    'Tangent Chain': 'Цепочка касания',
    'Review Thin Extrude chains': 'Проверка цепочек тонкого выдавливания',
    'Thin Extrude operation': 'Операция тонкого выдавливания',
    'The edit changes one or more saved tangent chains. Review the highlighted curves before applying the edit.':
        'Правка меняет сохранённые касательные цепочки. Проверьте выделенные кривые перед применением.',
    'Connected paths: {before} → {after}': 'Связанные цепочки: {before} → {after}',
    'Retained curves': 'Сохранённые кривые', 'Added curves': 'Добавленные кривые',
    'Removed curves': 'Исключённые кривые', 'Reversed curves': 'Кривые с изменённым направлением',
    'Apply reviewed changes': 'Применить изменения',
    'Apply and Finish Sketch': 'Применить и завершить эскиз',
    'Open each changed chain in the list before applying.': 'Перед применением откройте каждую изменённую цепочку.',
    'The model changed. Reopen the operation to review the current chains.':
        'Модель изменилась. Откройте операцию снова, чтобы проверить текущие цепочки.',
    'Wall Thickness': 'Толщина стенки', 'Wall Location': 'Расположение стенки',
    'Center': 'По центру', 'Side 1': 'Сторона 1', 'Side 2': 'Сторона 2',
    'Pick profiles on the same plane. Hold Ctrl or Shift to add a sketch from the Browser or Timeline.':
        'Выберите профили в одной плоскости. Ctrl или Shift добавляет эскиз из браузера или истории.',
    'Side 1 follows the left of an open chain or the material side of a closed region.':
        'Сторона 1 идёт слева от открытой цепочки или со стороны материала замкнутой области.',
    'Scale factor': 'Коэффициент', 'Scale factor X': 'Коэффициент X',
    'Scale factor Y': 'Коэффициент Y', 'Scale factor Z': 'Коэффициент Z',
    'Mirror plane': 'Плоскость отражения', 'Planar face': 'Плоская грань',
    'Reference face': 'Опорная грань', 'Click a planar mirror face.': 'Щёлкните плоскую грань для отражения.',
    'Mirror requires a planar face.': 'Для отражения нужна плоская грань.',
    'Select a planar face or construction plane.': 'Выберите плоскую грань или вспомогательную плоскость.',
    'Total count X': 'Всего по X', 'Total count Y': 'Всего по Y',
    'Total instances on this axis, including the original.': 'Общее число экземпляров по оси, включая оригинал.',
    'Feature Pattern': 'Массив операций', 'Edit Feature Pattern': 'Изменить массив операций',
    'Operations to Pattern': 'Операции для массива', 'Target body': 'Целевое тело',
    'Identical: repeat only the selected operations, in their original Timeline order.':
        'Идентично: повторить только отмеченные операции в исходном порядке истории.',
    'Compute Type': 'Тип расчёта', 'Adjust': 'Пересчитать',
    'Adjust: recalculate one simple Hole to the same planar face.':
        'Пересчитать простое отверстие до той же плоской грани для каждой копии.',
    'Adjust supports one simple Hole to a planar depth face.':
        'Можно пересчитать одно простое отверстие до плоской грани.',
    'Adjust supports one simple, flat-tip Hole with a planar face as its depth limit.':
        'Можно пересчитать одно прямое отверстие с плоским дном и пределом по плоской грани.',
    'Use single-operation pattern': 'Массив одной операции',
    '{steps} operations · {count} enabled instances': 'Операций: {steps} · включено экземпляров: {count}',
    'Choose operations affecting the same named solid body.': 'Отметьте операции, изменяющие одно и то же тело.',
    'Show the target body before patterning its operations.': 'Сначала покажите целевое тело в браузере модели.',
    'Face Pattern': 'Массив граней', 'Edit Face Pattern': 'Изменить массив граней',
    'Pattern Selected Faces': 'Массив выбранных граней', 'Pattern Features': 'Массив операций',
    'Mirror Component': 'Отразить компонент',
    'The mirror makes a separate component and rebuilds when the source geometry changes.': 'Отражение создаёт отдельный компонент и перестраивается при изменении исходной геометрии.',
    '{name} (mirrored)': '{name} (отражение)',
    'Select one original independent local root component with no linked or nested copies.': 'Выберите один исходный независимый компонент в корне, без связанных и вложенных копий.',
    'The component context changed. Open the command again.': 'Контекст компонента изменился. Откройте команду заново.',
    'The selected mirror plane is suppressed or blocked.': 'Плоскость отражения подавлена или недоступна.',
    'The mirror plane must be an earlier construction plane.': 'Плоскость отражения должна быть создана на более раннем шаге.',
    'A reflected component body overlaps another body; choose a different mirror plane.': 'Отражённое тело пересекается с другим телом. Выберите другую плоскость отражения.',
    'The original component membership changed. Create the mirror again.': 'Состав исходного компонента изменился. Создайте отражение заново.',
    'Component Pattern on Path': 'Массив компонентов по траектории',
    'Edit Component Pattern on Path': 'Изменить массив компонентов по траектории',
    'Edit Circular Component Pattern': 'Изменить круговой массив компонентов',
    'Select an earlier construction axis.': 'Выберите вспомогательную ось из предыдущего шага.',
    'Select one original local root component in the Browser.': 'Выберите в браузере один исходный локальный компонент в корне.',
    'Rectangular Component Pattern': 'Прямоугольный массив компонентов',
    'Circular Component Pattern': 'Круговой массив компонентов',
    'Copies turn with the pattern around the world origin.':
        'Копии поворачиваются вместе с массивом вокруг начала координат.',
    'Use an odd count for a symmetric circular pattern.':
        'Укажите нечётное число позиций для симметричного кругового массива.',
    'Enter a non-zero angular extent smaller than 360°.':
        'Укажите ненулевой размах по углу меньше 360°.',
    'Total extent': 'Общий размах',
    'Ground Plane': 'Плоскость земли',
    'Ground Shadow': 'Тень на земле',
    'Ground Reflection': 'Отражение на земле',
    'Show a neutral mirror of visible solid bodies in the ground':
        'Показать однотонное отражение видимых твёрдых тел на подложке',
    'Cast a directional shadow from visible solid bodies onto the ground':
        'Показать направленную тень видимых твёрдых тел на подложке',
    'Show a display-only floor in the shaded Design viewport':
        'Показать подложку в затенённом 3D-виде без изменения геометрии',
    'Use a second direction': 'Использовать второе направление',
    'Direction {n}': 'Направление {n}',
    'Count (including original)': 'Количество (включая исходный)',
    'Linked copies to create: {n}': 'Будет создано связанных копий: {n}',
    'Select one original local root component in the Browser.':
        'Выберите один исходный локальный компонент верхнего уровня в браузере модели.',
    'Choose distinct world axes for the component pattern.': 'Выберите разные глобальные оси массива компонентов.',
    'Use 2 to 24 positions per axis, with an odd count for Symmetric.':
        'Укажите от 2 до 24 позиций на ось. Для симметрии количество должно быть нечётным.',
    'A component pattern supports up to 24 positions, including the original.':
        'Массив поддерживает до 24 позиций, включая исходную.',
    'A linked occurrence already occupies a component pattern position.':
        'Одну из позиций массива уже занимает связанный экземпляр.',

    'Faces to Pattern': 'Грани для массива', 'pattern faces': 'грани для массива',
    'Rectangular': 'Прямоугольный', 'Circular': 'Круговой', 'Path': 'По траектории',
    'Direction 1': 'Первое направление', 'Direction 2': 'Второе направление',
    'Pick Straight Edge': 'Выбрать прямое ребро',
    'Quantity X': 'Количество по X', 'Quantity Y': 'Количество по Y',
    'Distance type X': 'Тип расстояния по X', 'Distance type Y': 'Тип расстояния по Y',
    'Distance X': 'Расстояние по X', 'Distance Y': 'Расстояние по Y', 'Path distance': 'Расстояние вдоль траектории',
    'Pattern instances': 'Экземпляры массива', 'Show instance markers': 'Показать метки экземпляров',
    'Click a green or grey instance marker to include or suppress it.':
        'Нажимайте на зелёные и серые метки, чтобы включать и исключать экземпляры.',
    'Instance markers overlap here. Use the instance list instead.':
        'Метки здесь перекрываются. Выберите экземпляр в списке.',
    'Select complete walls and the floor or top of a local recess or protrusion.':
        'Выберите все стенки и дно углубления или верхнюю грань выступа.',
    '{count} faces selected': 'Выбрано граней: {count}',
    'Keep at least one pattern instance besides the original.': 'Оставьте хотя бы один экземпляр помимо оригинала.',
    'Select the faces to pattern in the scene.': 'Выберите грани для массива на холсте.',
    '{operation}: {count} enabled instances': '{operation}: включено экземпляров: {count}',
    'Spacing': 'Интервал', 'Extent': 'Размах',
    'Spacing X': 'Интервал X', 'Spacing Y': 'Интервал Y',
    'Extent X': 'Размах X', 'Extent Y': 'Размах Y',
    'Distribution X': 'Распределение X', 'Distribution Y': 'Распределение Y',
    'Symmetric X': 'Симметрично по X', 'Symmetric Y': 'Симметрично по Y',
    'Spacing is between copies. Extent is the full end-to-end distance.':
        'Интервал задаёт шаг между копиями. Размах задаёт расстояние между крайними копиями.',
    'Keep the original in the middle. An active symmetric direction needs an odd count.':
        'Оригинал остаётся в центре. Для активного симметричного направления нужно нечётное количество.',
    'A symmetric direction needs an odd count to keep the original in the center.':
        'Для сохранения оригинала в центре задайте нечётное количество.',
    'Direction X': 'Направление X', 'Direction Y': 'Направление Y',
    'The two active pattern directions cannot be parallel.': 'Два активных направления массива не могут быть параллельны.',
    'Edit Pattern on Path': 'Изменить массив по траектории',
    'Orientation': 'Ориентация', 'Identical': 'Как у оригинала', 'Path Direction': 'По касательной',
    'Identical keeps the original pose. Path Direction follows the tangent of one straight segment or circular arc.':
        'Первый режим сохраняет ориентацию оригинала. Второй разворачивает копии по касательной к одному отрезку или круговой дуге.',
    'Path Direction currently needs one straight segment or one open circular arc.':
        'Для поворота по касательной выберите один прямой отрезок или одну незамкнутую круговую дугу.',
    'Pattern on Path': 'Массив по траектории', 'Choose a sketch path': 'Выберите траекторию эскиза',
    'Sketch path': 'Траектория эскиза', 'Path length': 'Длина траектории', 'Reverse path': 'Обратное направление',
    'Full path': 'Вся траектория', 'Total count': 'Всего экземпляров', 'Distribution': 'Распределение',
    'Choose one or more bodies to pattern.': 'Выберите одно или несколько тел для массива.',

    'Rectangular pattern': 'Прямоугольный массив', 'Edit Rectangular pattern': 'Изменить прямоугольный массив',
    'Circular pattern': 'Круговой массив', 'Edit Circular pattern': 'Изменить круговой массив',
    'Bodies to Pattern': 'Тела для массива', 'pattern bodies': 'тела для массива',
    '{count} bodies selected': 'Выбрано тел: {count}',
    '{count} enabled instances · {bodies} new bodies': 'Включено экземпляров: {count} · новых тел: {bodies}',
    'Start Point': 'Начальная точка', 'Pick Start Point on Path': 'Указать начало на траектории',
    'Click the path…': 'Щёлкните по траектории…',
    'Click closer to the visible sketch path.': 'Щёлкните ближе к видимой линии эскиза.',
    'The selected start point leaves no usable length for the pattern.':
        'От выбранной начальной точки недостаточно места для массива.',
    'A symmetric path pattern needs an odd count to keep the original in the center.':
        'Для симметрии на траектории нужно нечётное число экземпляров.',
    'The symmetric extent would go past an end of the sketch path.':
        'Симметричный размах выходит за пределы траектории.',
    'A symmetric circular pattern needs an odd count to keep the original in the center.':
        'Для симметричного кругового массива нужно нечётное число экземпляров.',
    'Full': 'Полный', 'Partial': 'Частичный', 'Symmetric': 'Симметричный',
    'Reverse direction': 'Обратное направление', 'Total angle (°)': 'Полный угол (°)',
    'Straight or circular edge': 'Прямое или круговое ребро',
    'Click closer to a straight or circular edge.': 'Щёлкните ближе к прямому или круговому ребру.',
    'Show this body in the Browser before selecting it.': 'Сначала покажите это тело в браузере модели.',
    'Choose a named sketch containing one continuous open path.':
        'Выберите именованный эскиз с одной непрерывной разомкнутой траекторией.',
    'Copies keep the original orientation and follow offsets from the start of the sketch path.':
        'Копии сохраняют ориентацию оригинала и перемещаются относительно начала траектории.',
    'Straight edge': 'Прямое ребро', 'Reference edge': 'Опорное ребро',
    'Click straight edge…': 'Щёлкните прямое ребро…', 'Edge selected · Change': 'Ребро выбрано · Изменить',
    'Select straight edge': 'Выбрать прямое ребро', 'Click a straight pattern edge.': 'Щёлкните прямое ребро оси массива.',
    'Select a straight edge or construction axis.': 'Выберите прямое ребро или вспомогательную ось.',
    'Components picks assigned bodies only. Switch to Bodies to select unassigned solids.':
        'В режиме компонентов выбираются только тела в компонентах. Для остальных тел выберите режим «Тела».',
    'Point Along Path': 'Точка вдоль траектории', 'Edit Point Along Path': 'Изменить точку вдоль траектории',
    'Plane Along Path': 'Плоскость вдоль траектории', 'Edit Plane Along Path': 'Изменить плоскость вдоль траектории',
    'Distance type': 'Тип расстояния', 'Relative position': 'Относительная позиция',
    'Distance along path': 'Расстояние вдоль траектории',
    'Select one open straight edge or circular arc for the path.': 'Выберите одно прямое ребро или незамкнутую дугу.',
    'Relative position must be between 0 and 1.': 'Относительная позиция должна быть от 0 до 1.',
    'Distance must lie within the selected path.': 'Расстояние должно быть в пределах выбранной траектории.',
    'Point Through Two Edges': 'Точка пересечения двух рёбер',
    'Ctrl-click two straight model edges that meet.': 'Выберите два пересекающихся прямых ребра модели с помощью Ctrl.',
    'Each edge needs a unique stable body identity.': 'Каждое ребро должно однозначно принадлежать стабильному телу.',
    'The edges are parallel or coincident.': 'Рёбра параллельны или лежат на одной прямой.',
    'The edges are skew and do not meet.': 'Рёбра скрещиваются и не имеют общей точки.',
    'Only the extensions intersect; choose edges that meet on their finite lengths.':
        'Пересекаются только продолжения рёбер. Выберите рёбра с общей точкой в их пределах.',
    'Point Through Three Planes': 'Точка через три плоскости',
    'Ctrl-click three reference planes or planar model faces.': 'Выберите три опорные плоскости или плоские грани с помощью Ctrl.',
    'The three planes do not meet at one stable intersection point.':
        'У трёх плоскостей нет одной устойчивой точки пересечения.',
    'Point At Center': 'Точка в центре',
    'Select one full circular edge, circular disk, spherical face or toroidal face.':
        'Выберите полное круглое ребро, диск, сферическую или тороидальную грань.',
    'The selected edge must be a full circle, not a circular arc.': 'Выбранное ребро должно быть полной окружностью, а не дугой.',
    'The planar face must be a disk with one full circular boundary.': 'Плоская грань должна быть диском с одной круглой границей.',
    'Point At Edge and Plane': 'Точка пересечения ребра и плоскости',
    'Ctrl-click one straight edge and one reference plane or planar face.':
        'Выберите прямое ребро и опорную плоскость или плоскую грань с помощью Ctrl.',
    'The edge lies in the plane and has no unique intersection point.': 'Ребро лежит в плоскости, единственной точки нет.',
    'The edge is parallel to the plane.': 'Ребро параллельно плоскости.',
    'The plane intersects the supporting line outside the selected edge.': 'Плоскость пересекает продолжение ребра за его пределами.',
    'Axis Perpendicular To Face': 'Ось перпендикулярно грани',
    'Ctrl-click one planar face or reference plane and one model vertex or construction point.':
        'Выберите плоскую грань или опорную плоскость и вершину модели или опорную точку с помощью Ctrl.',
    'The axis passes through the selected point along the plane normal, even off the face.':
        'Ось проходит через выбранную точку по нормали к плоскости, даже если точка не лежит на грани.',
    'Select one straight edge or one cylindrical, conical or toroidal face.':
        'Выберите одно прямое ребро либо цилиндрическую, коническую или тороидальную грань.',
    'Choose a native cylindrical, conical or toroidal face.':
        'Выберите цилиндрическую, коническую или тороидальную грань модели.',
    'Axis Through Two Planes': 'Ось через две плоскости',
    'Select two reference planes or planar model faces.': 'Выберите две опорные плоскости или плоские грани модели.',
    'Coincident planes do not define a unique axis.': 'Совпадающие плоскости не задают единственную ось.',
    'Parallel planes do not meet on a unique axis.': 'Параллельные плоскости не пересекаются по единственной оси.',
    'Perpendicular Plane': 'Перпендикулярная плоскость',
    'Ctrl-click a planar face or reference plane and one straight edge lying in it.':
        'Выберите плоскую грань или плоскость и лежащее в ней прямое ребро с помощью Ctrl.',
    'Select one straight model edge lying in the support plane.': 'Выберите одно прямое ребро, лежащее в опорной плоскости.',
    'Both endpoints of the selected edge must lie in the support plane.': 'Оба конца выбранного ребра должны лежать в опорной плоскости.',
    'Plane Through Two Edges': 'Плоскость через два ребра',
    'Ctrl-click two straight model edges before starting this command.':
        'Перед запуском команды выберите два прямых ребра с помощью Ctrl.',
    'Select two straight model edges.': 'Выберите два прямых ребра модели.',
    'Collinear edges do not define a unique plane.': 'Рёбра на одной прямой не определяют единственную плоскость.',
    'The selected edges are skew and do not lie in one plane.': 'Выбранные рёбра скрещиваются и не лежат в одной плоскости.',
    'Tangent Plane': 'Касательная плоскость',
    'Angle from the middle of the cylindrical face (°)': 'Угол от середины цилиндрической грани (°)',
    'Select one cylindrical face for the tangent plane.': 'Выберите одну цилиндрическую грань для касательной плоскости.',
    'This angle touches outside the selected cylindrical face.': 'При таком угле точка касания находится вне выбранной грани.',
    'The model changed while creating the tangent plane.': 'Модель изменилась во время создания касательной плоскости.',
    'Move / Copy': 'Переместить / копировать', 'Scale': 'Масштаб', 'Dimension': 'Размер',
    'Sketch Dimension': 'Размер эскиза', 'Project / Include': 'Проецировать / включить', 'Split Face': 'Разделить грань', 'Split Body': 'Разделить тело',
    'Zoom to fit': 'Вписать модель', 'Undo': 'Отменить действие', 'Redo': 'Повторить действие',
    'Rename body': 'Переименовать тело', 'Delete body…': 'Удалить тело…', 'Select body': 'Выбрать тело',
    'Invert Selection': 'Обратить выделение',
    'Select Other': 'Выбрать другой объект', 'Clear selection': 'Снять выделение',
    'Repeat Last Command': 'Повторить последнюю команду',
    'Spacebar repeats the last command': 'Пробел повторяет последнюю команду',
    'Save As Mesh…': 'Сохранить как сетку…',
    'Capture Image': 'Снимок модели', 'Capture Image…': 'Снимок модели…',
    'Resolution': 'Разрешение', 'Transparent background': 'Прозрачный фон',
    'Seed and Boundary': 'Выделение по исходной грани и границам',
    'Seed and Boundary…': 'По исходной грани и границам…',
    'Select Faces': 'Выделить грани',
    'Faces inside boundary: {count}': 'Граней внутри границ: {count}',
    'Select one solid face and Ctrl-click its boundary edges.':
        'Выберите одну грань тела и укажите граничные рёбра, удерживая Ctrl.',
    'Each boundary edge must join two faces of the seed body.':
        'Каждое граничное ребро должно соединять две грани исходного тела.',
    'The seed body has non-manifold face adjacency.': 'У исходного тела неманифолдное соединение граней.',
    'The boundary is open, leaks, or includes edges outside the seed region.':
        'Граница разомкнута или содержит рёбра вне выбранного участка.',
    'The seed must belong to exactly one solid body.': 'Исходная грань должна принадлежать ровно одному телу.',
    'The seed face and its enclosed region must be visible.': 'Исходная грань и ограниченный участок должны быть видимы.',
    'Some edges of the seed body have no unique selection identity.': 'Некоторые рёбра исходного тела нельзя однозначно выбрать.',
    'The enclosed region contains faces shared by more than one body.':
        'У ограниченного участка есть грани, общие для нескольких тел.',
    'The visible solid changed before applying the selection.': 'Видимое тело изменилось до применения выделения.',
    'Starts with a conservative box around all visible bodies.':
        'Начальная область с запасом охватывает все видимые тела.',
    'The visible solids changed. Reopen Select by Boundary.':
        'Видимые тела изменились. Откройте выделение по объёму снова.',
    'Select by Boundary': 'Выделить по объёму', 'Select by Boundary…': 'Выделить по объёму…',
    'Include intersecting or touching bodies': 'Включать пересекающиеся и касающиеся тела',
    'No visible solid bodies match this volume.': 'В этом объёме нет подходящих видимых тел.',
    'Set an upper value greater than the lower value on all axes.':
        'Задайте верхнюю границу больше нижней для каждой оси.',
    'Select by Name…': 'Выделить по имени…', 'Select by Name': 'Выделить по имени',
    'Select by Size…': 'Выделить по габариту…', 'Select by Size': 'Выделить по габариту',
    'Object name': 'Имя объекта', 'Type part of an object name': 'Введите часть имени объекта',
    'World axis': 'Мировая ось', 'Bounds size': 'Габарит по оси',
    'At least': 'Не меньше', 'At most': 'Не больше', 'Between': 'В диапазоне',
    'Size': 'Размер', 'Upper limit': 'Верхняя граница', 'Objects that match': 'Найденные объекты',
    'Set Current View as Front': 'Сделать текущий вид передним',
    'Reset Front View': 'Сбросить передний вид',
    'Use an upright orthographic side view to set Front.': 'Выберите боковой ортографический вид без поворота экрана.',
    'Current side view is now Front.': 'Текущий боковой вид стал передним.',
    'Default Front restored.': 'Восстановлен передний вид по умолчанию.',
    'Selection priority': 'Приоритет выделения', 'Selection region': 'Область выделения',
    'Solid faces': 'Грани тел', 'Solid edges': 'Рёбра тел', 'Solid vertices': 'Вершины тел',
    'Sketch profiles': 'Профили эскизов', 'Curves and axes': 'Кривые и оси', 'Sketch text': 'Текст эскизов',
    'Sketch and construction points': 'Точки эскизов и вспомогательные точки',
    'Sketch dimensions and constraints': 'Размеры и ограничения эскизов',
    'Planes': 'Плоскости', 'Whole bodies': 'Целые тела', 'Select all': 'Выбрать всё',
    'Freeform lasso': 'Лассо', 'Paint': 'Кисть выделения', 'Automatic': 'Автоматически',
    'Document Settings': 'Настройки документа', 'Named Views': 'Именованные виды', 'Origin': 'Начало координат',
    'Sketches': 'Эскизы', 'Construction planes': 'Вспомогательные плоскости',
    'Joint Origins': 'Начала соединений', 'Selection Sets': 'Наборы выделения',
    'Project model tree': 'Дерево модели проекта',
    '{name} · Active': '{name} · Активен',
    'Active component for new solid primitives (root XYZ).':
        'Новые примитивы добавляются в активный компонент в координатах проекта.',
    'Component visibility does not change the visibility settings of its bodies.':
        'Видимость компонента не меняет настройки видимости отдельных тел.',
    'Hidden by its component. This eye controls the individual body setting.':
        'Тело скрыто компонентом. Значок глаза управляет видимостью самого тела.',
    'Translate Component…': 'Переместить компонент…',
    'Translate Component': 'Переместить компонент',
    'Position and Rotate…': 'Переместить и повернуть…',
    'Position and Rotate Components': 'Перемещение и поворот компонентов',
    'Capture Rigid Positions': 'Зафиксировать положения с поворотом',
    'Offset / Rotation': 'Смещение / поворот',
    'Apply Motion to All': 'Применить движение ко всем',
    'Use the same offsets and angles, but keep each pivot.': 'Те же смещения и углы, но у каждого свой центр.',
    'Translation Handles': 'Стрелки и плоскости',
    'Rotation Rings': 'Кольца поворота',
    'Angles (root axes)': 'Углы по осям корня',
    'Pivot (root coordinates)': 'Центр поворота (XYZ корня)',
    'Keep Pose When Changing Pivot': 'Не двигать деталь при смене центра',
    'Body Bounds Center': 'Центр габаритов',
    'Root Origin': 'Начало координат',
    'Pick Pivot Vertex': 'Выбрать вершину центра',
    'Drag rings or enter angles around the selected pivot.': 'Потяни кольцо или введи угол поворота вокруг выбранного центра.',
    'Drag the root axes or planes. Switch to rotation rings to turn the component.':
        'Потяни стрелку или плоскость. Для поворота переключись на кольца.',
    'Click a visible vertex on the selected component.': 'Выбери видимую вершину выбранного компонента.',
    'Click a vertex on the selected component in its saved position.': 'Выбери вершину компонента в его сохранённом положении.',
    'Position Selected Components…': 'Переместить выбранные компоненты…',
    'Position Components': 'Переместить компоненты',
    'Capture Positions': 'Зафиксировать положения',
    'Edit Captured Positions': 'Изменить зафиксированные положения',
    'Update Captured Positions': 'Обновить положения',
    'Review component positions': 'Проверить положения компонентов',
    'Staged XYZ': 'Заданные XYZ',
    'Revert Selected': 'Вернуть выбранный',
    'Revert All Positions': 'Вернуть все положения',
    'Apply Offset to All': 'Применить смещение ко всем',
    'Previous placement offset XYZ: ({position}) {unit}': 'Предыдущее смещение XYZ: ({position}) {unit}',
    '{changed} of {total} positions changed.': 'Изменено положений: {changed} из {total}.',
    'Choose a component and adjust its XYZ offset. All positions are captured together.':
        'Выбери компонент и задай смещение XYZ. Все положения сохраняются одним шагом.',
    'Select a row to drag that component by an axis or plane, or enter XYZ. Capture all positions together.':
        'Выбери строку и потяни стрелку или плоскость в 3D-виде. Можно ввести XYZ. Все положения сохраняются одним шагом.',
    'All selected components must be visible in the current model to capture their positions.':
        'Для фиксации положений покажи все выбранные компоненты.',
    'Activate Root and finish the active operation before positioning components.':
        'Активируй корневой компонент и заверши текущую операцию.',
    'Only the last captured position set can be edited.': 'Можно изменить только последнюю операцию фиксации положений.',
    'Select 2 to 12 distinct independent root components.': 'Выбери от 2 до 12 разных независимых корневых компонентов.',
    'Choose independent components created in this design.': 'Выбери независимые компоненты, созданные в этом проекте.',
    'The model changed. Reopen the position set.': 'Модель изменилась. Открой перемещение компонентов снова.',
    'The captured set no longer matches its source components.': 'Зафиксированные положения больше не соответствуют исходным компонентам.',
    'A selected component is no longer active.': 'Один из выбранных компонентов больше не активен.',
    'The component position set is unavailable.': 'Фиксация положений компонентов недоступна.',
    'Check Final Overlaps': 'Проверить пересечения',
    'Position overlap results': 'Пересечения в проверенных положениях',
    'Compare solid overlap volumes at the current and proposed positions, including hidden bodies. The movement path is not checked.':
        'Сравни объёмы пересечений тел в текущих и новых положениях, включая скрытые тела. Траектория не проверяется.',
    'Position overlap review incomplete: {count} issues.': 'Проверка пересечений не завершена: ошибок {count}.',
    'No solid overlaps at the proposed positions.': 'В новых положениях пересечений тел нет.',
    'Solid overlaps at final positions: {count}.': 'Пересечений в конечных положениях: {count}.',
    'New overlap': 'Новое пересечение',
    'Increased overlap': 'Пересечение увеличилось',
    'Existing overlap': 'Без изменений',
    'Reduced overlap': 'Пересечение уменьшилось',
    'Cleared overlap': 'Пересечение устранено',
    'Position sets support assemblies of up to 100 solid bodies.': 'Поддерживаются сборки не более чем из 100 твёрдых тел.',
    'Capture Position': 'Зафиксировать положение',
    'Revert Position': 'Вернуть положение',
    'Saved placement offset XYZ: ({position}) {unit}': 'Сохранённое смещение XYZ: ({position}) {unit}',
    'Preview placement offset XYZ: ({position}) {unit}': 'Смещение предпросмотра XYZ: ({position}) {unit}',
    'Enter offsets along the root axes. Preview does not change the saved model.':
        'Введи смещения вдоль осей сборки. Предпросмотр не меняет сохранённую модель.',
    'Drag an arrow or plane in the view, or enter XYZ offsets. Capture to save the position.':
        'Потяни стрелку или плоскость в 3D-виде либо введи смещения XYZ. Затем зафиксируй положение.',
    'Show the component in the current model to preview its position.':
        'Покажи компонент в текущей модели для предпросмотра положения.',
    'Duplicate as New Component…': 'Дублировать как новый компонент…',
    'Appearance tab': 'Оформление', 'Navigation tab': 'Навигация', 'Graphics tab': 'Графика',
    'Modeling tab': 'Моделирование', 'Files tab': 'Файлы',
    'Interface language': 'Язык интерфейса', 'English': 'Английский', 'Russian': 'Русский',
    'Text scale (%)': 'Масштаб текста (%)', 'Toolbar icon size': 'Размер значков ленты',
    'Compact toolbar': 'Компактная лента', 'Show toolbar command names': 'Показывать названия команд на ленте',
    'Show tooltips': 'Показывать всплывающие подсказки', 'Show drawing hints': 'Показывать подсказки при построении',
    'Navigation cube size': 'Размер куба навигации', 'Resize navigation cube with the canvas': 'Масштабировать куб вместе с холстом',
    'Middle button orbits': 'Вращать средней кнопкой мыши', 'Reverse wheel direction': 'Инвертировать колёсико мыши',
    'Zoom speed (%)': 'Скорость масштабирования (%)',
    'Keep the vertical axis upright when orbiting': 'Сохранять вертикальную ось при вращении',
    'Animate view transitions': 'Анимировать смену вида', 'Touchpad pan and pinch gestures': 'Жесты прокрутки и масштабирования на тачпаде',
    'Graphics preset': 'Профиль графики', 'Smooth edges (FXAA)': 'Сглаживание краёв (FXAA)',
    'Default visual style': 'Стиль отображения по умолчанию', 'Selection highlights': 'Подсветка выделения',
    'New project length units': 'Единицы длины в новых проектах',
    'Length precision (decimal places)': 'Точность длины (знаков после запятой)',
    'Angle precision (decimal places)': 'Точность углов (знаков после запятой)',
    'Automatically look at the active sketch plane': 'Автоматически поворачивать вид к плоскости эскиза',
    'Sketch grid step (mm)': 'Шаг сетки эскиза (мм)', 'Snap to points and intersections': 'Привязка к точкам и пересечениям',
    'Select through model': 'Выбирать сквозь модель',
    'Show available recovery files on the start screen': 'Показывать копии для восстановления на стартовом экране',
    'Recovery folder': 'Папка для копий восстановления', 'Keep latest recovery files (0 keeps all)':
        'Хранить последние копии восстановления (0 — хранить все)',
    'Shortcuts': 'Горячие клавиши', 'Command': 'Команда', 'Shortcut': 'Сочетание клавиш',
    'Find a shortcut': 'Найти сочетание клавиш', 'Reset shortcuts': 'Сбросить сочетания клавиш',
    'Reset this page': 'Сбросить настройки страницы', 'Default application folder': 'Папка приложения по умолчанию',
    'Selection Filters': 'Фильтры выделения', 'Restore visibility': 'Восстановить видимость',
    'Show all bodies and sketches': 'Показать тела и эскизы', 'Hide selected objects': 'Скрыть выбранное',
    'Isolate selected bodies': 'Изолировать выбранные тела', 'New body': 'Новое тело',
    'Select in scene': 'Выбрать в сцене', 'Cancel selection': 'Отменить выбор', 'Confirm operation': 'Применить операцию',
    'Cancel operation': 'Отменить операцию', 'Edit Feature': 'Редактировать операцию',
    'Reselect Geometry…': 'Перевыбрать геометрию…', 'Show result in scene': 'Показать результат в сцене',
    'Profiles': 'Профили', 'Axis': 'Ось', 'Distance': 'Расстояние', 'Operation': 'Операция',
    'Taper angle': 'Угол уклона', 'Extent': 'Граница', 'Direction': 'Направление',
    'Constraints': 'Ограничения', 'Coincident': 'Совпадение', 'Horizontal': 'Горизонтальность',
    'Vertical': 'Вертикальность', 'Perpendicular': 'Перпендикулярность',
    'Sketch grid': 'Сетка эскиза', 'Snap to grid': 'Привязка к сетке', 'Show profiles': 'Показать профили',
    'Show points': 'Показать точки', 'Show dimensions': 'Показать размеры', 'Show constraints': 'Показать ограничения',
    'Options': 'Параметры', 'Feature Options': 'Параметры инструмента',
    'Curvature Comb': 'Гребёнка кривизны', 'Toggle Curvature Display': 'Показать или скрыть кривизну',
    'Scale (mm²)': 'Масштаб (мм²)',
    'Remove Spline Fit Point…': 'Удалить точку сплайна…',
    'Remove this point and keep the previewed spline?': 'Удалить точку и оставить показанную форму сплайна?',
    'Fit point removed.': 'Точка сплайна удалена.',
    'Deactivate Tangent Handle': 'Отключить ручку касательной',
    'Remove this tangent handle and keep the previewed spline?': 'Убрать ручку касательной и оставить показанную форму сплайна?',
    'Tangent handle deactivated.': 'Ручка касательной отключена.',
    'Activate Curvature Handle': 'Активировать ручку кривизны',
    'Edit Curvature Handle': 'Изменить ручку кривизны',
    'Curvature Handle: drag either orange grip. Esc cancels.':
        'Ручка кривизны: перетащите любой оранжевый маркер. Esc отменяет.',
    'Set Fit-Point Curvature…': 'Задать кривизну в точке сплайна…',
    'Remove Curvature Target…': 'Удалить заданную кривизну…',
    'Signed curvature (1/{unit}):': 'Кривизна со знаком (1/{unit}):',
    'Enter a numeric curvature value.': 'Введите числовое значение кривизны.',
    'Keep the previewed curvature? Fit points and tangent directions stay fixed.':
        'Оставить показанную кривизну? Опорные точки и направления касательных не изменятся.',
    'Keep the spline without this curvature target?': 'Оставить сплайн без заданной кривизны в этой точке?',
    'Spline curvature target removed.': 'Заданная кривизна удалена.',
    'Spline curvature updated.': 'Кривизна сплайна обновлена.',
    'Interior spline tangent updated.': 'Касательная во внутренней точке сплайна изменена.',
    'Close Fit Spline…': 'Замкнуть сплайн…', 'Open Fit Spline…': 'Разомкнуть сплайн…',
    'Keep the previewed spline?': 'Оставить показанную форму сплайна?',
    'Fit spline closed.': 'Сплайн замкнут.', 'Fit spline opened.': 'Сплайн разомкнут.',
    'Insert Spline Control Point': 'Вставить управляющую точку сплайна',
    'Increase Spline Degree…': 'Повысить степень сплайна…',
    'Reduce Spline Degree…': 'Понизить степень сплайна…',
    'Maximum allowed deviation ({unit}):': 'Допустимое отклонение ({unit}):',
    'Enter a numeric deviation limit.': 'Введите числовой допуск отклонения.',
    'The cubic approximation keeps both endpoints and their tangents.\n'
    'Conservative deviation bound: {value} {unit}. Keep the previewed curve?':
        'Кубическое приближение сохраняет концы и касательные.\n'
        'Верхняя оценка отклонения: {value} {unit}. Оставить показанную кривую?',
    'Reducing the degree exceeds the selected deviation limit.': 'Понижение степени превышает заданный допуск.',
    'Spline degree reduced to 3.': 'Степень сплайна понижена до 3.',
    'Keep the refined control frame and unchanged curve?': 'Сохранить новый управляющий каркас без изменения кривой?',
    'Spline degree increased without changing the curve.': 'Степень сплайна повышена без изменения кривой.',
    'Click a point on the spline to refine its control frame. Esc cancels.':
        'Выберите точку на сплайне, чтобы уточнить управляющий каркас. Esc отменяет.',
    'Control point inserted without changing the spline shape.':
        'Управляющая точка добавлена без изменения формы сплайна.',




    'Copy Blend as Independent Curve': 'Копировать переход как независимую кривую',
    'Blend copied as an independent curve.': 'Переход скопирован как независимая кривая.',
    'Change Blend Continuity…': 'Изменить гладкость перехода…',
    'Switch to Curvature Blend (G2)…': 'Переключить на переход по кривизне (G2)…',
    'Switch to Tangent Blend (G1)…': 'Переключить на касательный переход (G1)…',
    'Inspect Blend Continuity': 'Проверить гладкость перехода',
    'Blend Continuity': 'Гладкость перехода',
    'Keep the previewed transition and both source curves?': 'Сохранить показанный переход и обе исходные кривые?',
    'Blend continuity updated.': 'Гладкость перехода обновлена.',
    'End {end}: gap {gap} {unit}, tangent angle {angle}°, curvature difference {curve}':
        'Конец {end}: зазор {gap} {unit}, угол касательных {angle}°, разность кривизны {curve}',
    'Edit Conic Rho': 'Изменить Rho конической кривой',
    'Drag Rho Handle': 'Перетащить ручку Rho',
    'Edit offset distance…': 'Изменить расстояние смещения…',
    'Edit two-sided offset distance…': 'Изменить двустороннее смещение…',
    'Distance ({unit}):': 'Расстояние ({unit}):',
    'Signed distance ({unit}):': 'Расстояние со знаком ({unit}):',
    'Edit Circular Pattern…': 'Изменить круговой массив…',
    'Edit Circular Pattern': 'Изменить круговой массив',
    'Include circular copy positions': 'Включить позиции кругового массива',
    'Original (0) is always included.': 'Исходный объект (0) всегда включён.',
    'Center Pivot on Selection': 'Поместить точку вращения в центр выделения',
    'Move Point to Point': 'Переместить из точки в точку',
    'Cancel Point Selection': 'Отменить выбор точки',
    'Use Sketch Origin': 'Вращать вокруг начала эскиза',
    'Preview in Canvas': 'Предпросмотр на холсте',
    'One Sketch per Layer': 'Отдельный эскиз на слой',
    'Keep the selected layers in independent sketches on the same support.':
        'Разместить выбранные слои в независимых эскизах на одной опоре.',
    'Sketches to create: {count}': 'Будет создано эскизов: {count}',
    'Pick Origin in Canvas': 'Указать начало на холсте',
    'Click the origin location on the selected plane.': 'Щёлкните в точке начала на выбранной плоскости.',
    'Drag the origin, scale handle or rotation handle. Nothing changes until OK.':
        'Перетащите начало или ручку масштаба или поворота. Изменения применятся после нажатия «ОК».',
    'Rotate the view to face the selected plane, then try again.':
        'Поверните вид лицом к выбранной плоскости и попробуйте ещё раз.',
    'The picked location is outside the supported coordinate range.':
        'Выбранная точка находится за пределами допустимых координат.',
    'Editable paths, not fills or stroke widths. SVG origin stays at the upper-left.':
        'Импортируются редактируемые контуры без заливки и толщины линий. Начало SVG остаётся слева вверху.',
    'Offset X': 'Смещение X', 'Offset Y': 'Смещение Y',
    'Horizontal Flip': 'Отразить по горизонтали', 'Vertical Flip': 'Отразить по вертикали',
    'XZ at origin': 'XZ в начале координат', 'YZ at origin': 'YZ в начале координат',
    'Allow rotated or tilted planes': 'Разрешить повёрнутые и наклонные плоскости',
    'Break Lost Projection Links': 'Разорвать потерянные связи',
    'Remove Lost Projections': 'Удалить потерянные проекции',
    'Explode Text': 'Разбить текст на кривые',
    'Explode Text…': 'Разбить текст на кривые…',
    'Text converted to editable outline curves.': 'Текст преобразован в редактируемые кривые.',
    'Convert this text to exact editable outline curves? The text and font settings will no longer be editable.':
        'Преобразовать текст в точные редактируемые кривые? После этого нельзя будет изменить надпись или шрифт.',
    'Use Numeric Parameters': 'Использовать числовые параметры',
    'Use Parameters': 'Использовать параметры',
    'Insert Parameter…': 'Вставить параметр…',
    'Expanded preview': 'Текст со значениями',
    'Draw Frame on Canvas': 'Нарисовать рамку на эскизе',
    'Calibrate Canvas': 'Откалибровать подложку',
    'Calibrate Canvas…': 'Откалибровать подложку…',
    'Apply Calibration': 'Применить калибровку',
    'Pick Again': 'Выбрать заново',
    'Use Sketch Axes': 'Использовать оси эскиза',
    'Select Second Direction': 'Выбрать второе направление',
    'Use Perpendicular Direction': 'Использовать перпендикулярное направление',
    'Change Direction': 'Изменить направление',
    'Angular Spacing': 'Угловое распределение',
    'Edit Sketch Mirror': 'Редактировать отражение эскиза',
    'Edit Sketch Mirror…': 'Редактировать отражение эскиза…',
    'Change Mirror Axis': 'Изменить ось отражения',
    'Show Suppression on Canvas': 'Показывать исключение копий на эскизе',
    'Change Center': 'Изменить центр',
    'Click a new sketch point or location for the center.': 'Выберите точку эскиза или место для нового центра.',
    'Offset distance updated.': 'Расстояние смещения изменено.',
    'Use line intersection': 'По пересечению прямых',
    'Between parallel lines': 'Между параллельными прямыми',
    'The radius is half the gap between the lines.': 'Радиус равен половине расстояния между прямыми.',
    'Click the first fillet station, then the part of the second line to keep.':
        'Укажите точку касания на первой прямой, затем сохраняемую часть второй.',
    'Contact station (0–1)': 'Точка касания вдоль прямой (0–1)',
    'Derived radius': 'Вычисленный радиус',
    'Flip retained side': 'Сохранить противоположные стороны',

    'Pick the part of each straight support you want to retain.': 'Укажите часть каждой прямой, которую нужно сохранить.',
    'Click the part of each straight line you want to keep.': 'Щёлкните по части каждой прямой, которую нужно сохранить.',

    'Edit sketch fillet…': 'Изменить скругление эскиза…',
    'Edit sketch chamfer…': 'Изменить фаску эскиза…',
    'Remove corner': 'Удалить обработку угла',
    'Sketch corner updated.': 'Обработка угла обновлена.',
    'Sketch corner removed. Original curves restored.': 'Обработка угла удалена. Исходные кривые восстановлены.',

    'Chamfer type': 'Тип фаски',
    'Equal distance': 'Равные отступы',
    'Two distances': 'Два отступа',
    'Distance and angle': 'Отступ и угол',
    'Second setback': 'Второй отступ',
    'Angle from first side': 'Угол от первой стороны',
    'Swap chamfer sides': 'Поменять стороны фаски',
    'Enter a positive distance for both sides.': 'Введите положительное расстояние для обеих сторон.',
    'Enter a signed distance. A negative value offsets to the opposite side.':
        'Введите расстояние со знаком. Отрицательное значение меняет сторону смещения.',

    'Conic Rho': 'Коэффициент Rho',
    'Rho between 0 and 1': 'Rho между 0 и 1',
    'Rho {rho}: {shape}. Keep the previewed curve?': 'Rho {rho}: {shape}. Оставить показанную кривую?',
    'Elliptical': 'эллиптическая', 'Parabolic': 'параболическая', 'Hyperbolic': 'гиперболическая',
    'Elliptical Conic': 'Эллиптическая кривая', 'Parabolic Conic': 'Параболическая кривая',
    'Hyperbolic Conic': 'Гиперболическая кривая',
    'Drag the orange shoulder to change Rho. Esc cancels.':
        'Перетащите оранжевый маркер, чтобы изменить Rho. Esc отменяет.',
    'Conic Rho updated.': 'Коэффициент Rho изменён.',
    'Blend Curve Type': 'Тип переходной кривой',
    'Tangent Blend Curve (G1)': 'Касательный переход (G1)',
    'Curvature Blend Curve (G2)': 'Переход по кривизне (G2)',
    'Blend Curve: click near the end of the first curve.': 'Щёлкните у нужного конца первой кривой.',
    'Blend Curve: choose the end of a second curve.': 'Выберите конец второй кривой.',
    'Click the first curve again to clear its selection.': 'Щёлкните первую кривую снова, чтобы отменить выбор.',
    'Click to keep the previewed Blend and both source curves.': 'Щёлкните, чтобы сохранить переход и обе исходные кривые.',
    'Blend added. Choose another pair or press Done.': 'Переход добавлен. Выберите другую пару или нажмите «Готово».',
    'Spline': 'Сплайн', 'Fit Point Spline': 'Сплайн по точкам',
    'Control Point Spline': 'Сплайн по управляющим точкам', 'Spline Degree': 'Степень сплайна',
    'Change Spline Degree': 'Изменить степень сплайна',
    'Sketch: Fit Point Spline': 'Эскиз: Сплайн по точкам',
    'Sketch: Control Point Spline': 'Эскиз: Сплайн по управляющим точкам',
    'Click the first point to close, or press Enter to finish open.':
        'Для замыкания щёлкните первую точку, для открытой кривой нажмите Enter.',
    'Arc Type': 'Тип дуги', 'Linetype': 'Тип линии', 'Look At': 'Взгляд на плоскость',
    'Sketch Grid': 'Сетка эскиза', 'Snap': 'Привязка', 'Slice': 'Сечение',
    'Show Profile': 'Показать профили', 'Show Points': 'Показать точки',
    'Horizontal / Vertical': 'Горизонталь / вертикаль', 'Fix / Unfix': 'Закрепить / открепить',
    'Find under-constrained geometry': 'Найти недоопределённое',
    'Highlight visible sketch geometry that can still change': 'Выделить видимую геометрию, которую ещё можно изменить',
    'Toggle Driven': 'Сделать справочным', 'Toggle Driving': 'Сделать управляющим',
    'Polygon': 'Многоугольник',
    'Circle / Arc Tangent Distance': 'Расстояние до касательной окружности или дуги',
    'The selected tangent does not touch the visible arc span.': 'Выбранная касательная не касается видимой части дуги.',
    'Sketch: 3-Point Arc': 'Эскиз: Дуга по трём точкам',
    'Sketch: Center Point Arc': 'Эскиз: Дуга из центра',
    'Sketch: Tangent Arc': 'Эскиз: Касательная дуга',
    '3-Point Arc': 'Дуга по трём точкам',
    'Center Point Arc': 'Дуга из центра', 'Tangent Arc': 'Касательная дуга',
    'Delete Coincident': 'Удалить совпадение',
    'Horizontal/Vertical': 'Горизонталь / вертикаль', 'Fix/UnFix': 'Закрепить / открепить',
    'MidPoint': 'Середина', 'Advanced constraints': 'Дополнительные ограничения',
    'Show Dimensions': 'Показать размеры', 'Show Constraints': 'Показать ограничения',
    'Show Construction Geometry': 'Показать вспомогательные линии',
    'Show Projected Geometry': 'Показать проекции', 'Grid and snapping': 'Сетка и привязки',
    '3D Sketch…': '3D-эскиз…',
    'Construction geometry': 'Вспомогательная геометрия', 'Select through the model': 'Выбирать сквозь модель',
    'Select a sketch profile, edge, or face in the canvas.': 'Выберите профиль эскиза, ребро или грань на холсте.',
    'Free Orbit': 'Свободное вращение', 'Constrained Orbit': 'Вращение с вертикальной осью',
    'Orbit options': 'Параметры вращения', 'Orbit': 'Вращение', 'Pan': 'Панорама', 'Zoom': 'Масштаб',
    'Zoom Window': 'Масштаб по рамке', 'Fit': 'Вписать модель', 'Display Settings': 'Настройки отображения',
    'Grid and Snaps': 'Сетка и привязки', 'More navigation tools': 'Другие инструменты навигации',
    'Camera Projection': 'Проекция камеры', 'Orthographic': 'Ортографическая', 'Perspective': 'Перспективная',
    'Perspective with Ortho Faces': 'Перспектива с ортографическими видами',
    'Standard Views': 'Стандартные виды', 'Workspace Appearance': 'Оформление рабочего пространства',
    'Visual Style': 'Стиль отображения', 'Layout Grid': 'Сетка рабочей плоскости',
    'Shaded': 'С заливкой', 'Shaded with Visible Edges Only': 'С заливкой и видимыми рёбрами',
    'Shaded with Hidden Edges': 'С заливкой и скрытыми рёбрами', 'Wireframe': 'Каркас',
    'Wireframe with Visible Edges Only': 'Каркас только с видимыми рёбрами',
    'Wireframe with Hidden Edges': 'Каркас со скрытыми рёбрами', 'Transparent': 'Прозрачный',
    'Hidden Edge Dimming': 'Яркость скрытых рёбер', 'Hidden Edge Dimming…': 'Яркость скрытых рёбер…',
    'Hidden edge dimming (%)': 'Яркость скрытых рёбер (%)', 'Invisible': 'Не видны',
    'Full strength': 'Полная яркость', 'Environment': 'Окружение',
    'Theme': 'Тема', 'Photo Booth': 'Фотостудия', 'River Rubicon': 'Рубикон',
    'Dark Sky': 'Тёмное небо', 'Infinity Pool': 'Бассейн', 'Grey Room': 'Серая комната',
    'Tranquility Blue': 'Спокойный синий', 'Graphics Preset': 'Качество графики',
    'Look At': 'Взгляд на объект', 'Fit / Zoom Window': 'Вписать / рамка',
    'View a planar object straight on': 'Посмотреть прямо на плоский объект',
    'Drag to orbit the model': 'Перетащите для вращения модели',
    'Drag a rectangle in the canvas to zoom': 'Нарисуйте рамку для приближения',
    'Viewports': 'Виды', 'Single View': 'Один вид', 'Multiple Views': 'Несколько видов',
    'Reset Views': 'Сбросить виды', 'Synchronize Views': 'Синхронизировать виды',
    'Active View: Visual Style': 'Активный вид: стиль отображения',
    'Active View: Camera': 'Активный вид: камера',
    'Apply Style to All Views': 'Применить стиль ко всем видам',
    'Incremental Move': 'Перемещение с шагом', 'Set Increments': 'Настроить шаг перемещения',
    'Set Increments…': 'Настроить шаг перемещения…', 'Move Distance': 'Линейный шаг',
    'Rotation Angle': 'Шаг вращения',
    'These increments apply to dragging handles, not to values you type.':
        'Шаг действует при перетаскивании рукояток, но не при ручном вводе.',
    'Layout Grid Lock': 'Зафиксировать шаг сетки', 'Snap to Grid': 'Привязка к сетке',
    'Measure': 'Измерить', 'Measurement': 'Измерение', 'Value': 'Значение', 'Results': 'Результаты',
    'Faces, Edges, Vertices': 'Грани, рёбра, вершины', 'Precision': 'Точность',
    'Length precision': 'Точность длин',
    'Faces': 'Грани', 'Edges': 'Рёбра', 'Vertices': 'Вершины',
    'Center Distance': 'Расстояние между центрами',
    'Section Analysis': 'Анализ сечения', 'Section': 'Сечение', 'Analysis': 'Анализ',
    'Curvature Comb Analysis': 'Гребёнка кривизны', 'New Curvature Comb Analysis…': 'Создать гребёнку кривизны…',
    'Select solid edges in the canvas.': 'Выберите рёбра твёрдого тела на холсте.',
    'Selected edges': 'Выбранные рёбра', 'Comb Scale': 'Масштаб гребёнки', 'Flip Comb': 'Развернуть гребёнку',
    'Some saved edges cannot be found. Reselect the edges to repair this analysis.':
        'Некоторые сохранённые рёбра не найдены. Заново выберите рёбра для анализа.',
    'Select at most 64 edges.': 'Выберите не более 64 рёбер.',
    'Curvature Map Analysis': 'Карта кривизны', 'New Curvature Map Analysis…': 'Создать карту кривизны…',
    'Gaussian': 'Гауссова', 'Principal Minimum': 'Минимальная главная', 'Principal Maximum': 'Максимальная главная',
    'Scale / Limit': 'Шкала / порог', 'Smooth': 'Плавная', 'Bands': 'Полосы',
    'Purple/blue: negative · Green: zero · Yellow/red: positive · Gray: undefined':
        'Фиолетовый и синий: отрицательная · Зелёный: ноль · Жёлтый и красный: положительная · Серый: не определена',
    'Green: meets limit · Red: outside limit · Gray: undefined':
        'Зелёный: в допуске · Красный: вне допуска · Серый: не определена',
    'Isocurve Analysis': 'Анализ изокривых', 'Isocurve Analysis…': 'Анализ изокривых…',
    'Temporary preview. Choose one rectangular face or one complete cylindrical side.':
        'Временный предпросмотр. Выберите прямоугольную грань или полную боковую поверхность цилиндра.',
    'Click one solid face in the canvas.': 'Щёлкните по одной грани твёрдого тела на сцене.',
    'Solid Face {number}': 'Грань тела №{number}',
    'Constant U (blue)': 'Постоянное U (синие)', 'Constant V (orange)': 'Постоянное V (оранжевые)',
    'Show Isocurve Curvature Comb': 'Показать гребёнку кривизны изокривых',
    'Straight isocurves have zero curvature.': 'Кривизна прямых изокривых равна нулю.',
    'Circular isocurve curvature: {value} {unit}⁻¹. Comb length is scaled for display.':
        'Кривизна круговой изокривой: {value} {unit}⁻¹. Длина зубцов масштабирована для отображения.',
    'Isocurve Analysis supports rectangular planar faces and complete cylindrical sides.':
        'Поддерживаются плоские прямоугольные грани и полные боковые поверхности цилиндров.',
    'Cylindrical Isocurve Analysis requires a complete 360° side, not a sector.':
        'Для изокривых нужна полная боковая поверхность цилиндра (360°), не сектор.',
    'Cylindrical Isocurve Analysis needs a cylindrical side without holes or irregular trims.':
        'Для изокривых нужна боковая поверхность цилиндра без отверстий и сложной обрезки.',
    'Planar Isocurve Analysis requires a rectangular face without holes.':
        'Для плоских изокривых нужна прямоугольная грань без отверстий.',
    'Open a solid model or start Isocurve Analysis from a surface in the Browser.':
        'Откройте твёрдое тело или запустите анализ из меню поверхности в дереве.',
    'Show the source surface in the Browser before inspecting it.':
        'Сначала покажите исходную поверхность в дереве.',
    'Custom Angle': 'Произвольный угол', 'Stripe Angle': 'Угол полос',
    'Rotation from vertical. Lock Stripes uses the captured camera as the angle reference.':
        'Поворот от вертикали. При фиксации полос угол отсчитывается от сохранённого ракурса.',
    'Environment Map Analysis': 'Анализ отражений',
    'New Environment Map Analysis…': 'Создать анализ отражений…',
    'Environment': 'Окружение',
    'Environment Rotation': 'Поворот окружения',
    'Exposure': 'Экспозиция',
    'Interference Target Type': 'Что проверить на пересечения',
    'Components selected: {count}': 'Выбрано компонентов: {count}',
    'Selected components': 'Выбранные компоненты',
    'Mirror Finish': 'Зеркальная поверхность',
    'Studio Panels': 'Студийные панели',
    'Overcast Window': 'Пасмурное окно',
    'Warm Workshop': 'Тёплая мастерская',
    'Analysis saved and visible.': 'Анализ сохранён и показан.',
    'Draft Analysis': 'Анализ уклонов', 'Zebra Analysis': 'Анализ «Зебра»',
    'New Draft Analysis…': 'Создать анализ уклонов…', 'New Zebra Analysis…': 'Создать анализ «Зебра»…',
    'Select a straight edge, an axis, or a planar face.': 'Выберите прямое ребро, ось или плоскую грань.',
    'High Quality': 'Высокое качество', 'Lock Stripes': 'Зафиксировать полосы',
    'Repeats': 'Количество полос', 'Vertical': 'По вертикали', 'Horizontal': 'По горизонтали',
    'Saved direction': 'Сохранённое направление', 'Flip Direction': 'Развернуть направление',
    'Negative Limit': 'Отрицательный предел', 'Positive Limit': 'Положительный предел', 'Tolerance Zone ±': 'Зона допуска ±',
    'Negative draft     Zero     Positive draft': 'Отрицательный      Ноль      Положительный',
    'Rename Analysis': 'Переименовать анализ', 'Construction axis': 'Вспомогательная ось',
    'Use material densities': 'Взять плотности материалов',
    'Copy the assigned body densities into this analysis.': 'Скопировать плотности выбранных тел в этот анализ.',
    'Assign a physical material to every selected body first.': 'Сначала назначьте материал каждому выбранному телу.',
    'Center of Mass': 'Центр масс', 'New Center of Mass…': 'Создать центр масс…',
    'Rename Center of Mass': 'Переименовать центр масс',
    'Select solid bodies in the canvas or Browser.': 'Выберите твёрдые тела на холсте или в дереве.',
    'Use explicit density (kg/m³)': 'Задать плотность (кг/м³)', 'Density (kg/m³)': 'Плотность (кг/м³)',
    'Density applies only to this analysis, not to the body appearance.':
        'Плотность используется только в этом анализе и не связана с внешним видом тела.',
    'Some saved bodies cannot be found. Reselect the bodies to repair this analysis.':
        'Некоторые сохранённые тела не найдены. Заново выберите тела для анализа.',
    'Analysis saved. Show it from the Analysis folder.': 'Анализ сохранён. Его можно показать в папке «Анализ».',
    'Saved bodies cannot be resolved. Edit to reselect them.': 'Сохранённые тела не найдены. Откройте анализ и выберите их заново.',
    'The marker is hidden because at least one selected body is hidden.': 'Маркер скрыт, потому что одно из выбранных тел скрыто.',
    'No density assigned. Showing the volume centroid.': 'Плотность не задана. Показан геометрический центр объёма.',
    'Enter a density for every selected body.': 'Задайте плотность для каждого выбранного тела.',
    'Mass uses the entered densities.': 'Масса рассчитана по заданной плотности.',
    'Density for {body}': 'Плотность тела «{body}»', 'Not set': 'Не задана', ' (hidden)': ' (скрыто)',
    'Center X': 'Центр X', 'Center Y': 'Центр Y', 'Center Z': 'Центр Z',
    'Mass': 'Масса', 'Central inertia': 'Тензор инерции относительно центра',
    'Interference': 'Проверка пересечений', 'All Visible': 'Все видимые',
    'Selected bodies': 'Выбранные тела', 'Bodies selected: {count}': 'Выбрано тел: {count}',
    'Include Coincident Faces': 'Включить совпадающие грани', 'Body pair': 'Пара тел',
    'Display units': 'Единицы вывода', 'Edit Selection': 'Изменить выбор', 'Compute': 'Рассчитать', 'Zoom to Result': 'Приблизить результат',
    'Show All Interferences': 'Показать все пересечения', 'Copy Results': 'Скопировать результаты',
    'No interferences detected.': 'Пересечений не обнаружено.', 'Interference Results': 'Результаты проверки пересечений',
    'Body {number}': 'Тело {number}', 'Checking candidate pairs…': 'Проверяются возможные пересечения…',
    'Checked {count} candidate pairs…': 'Проверено пар-кандидатов: {count}…',
    'Checked {count} of {total} possible body pairs.': 'Проверено возможных пар тел: {count} из {total}.',
    'Found {count} interference or contact groups.': 'Найдено групп пересечений или контакта: {count}.',
    'Some pairs could not be evaluated ({count}).': 'Не удалось проверить некоторые пары ({count}).',
    'Interference check stopped.': 'Проверка пересечений остановлена.',
    'Body visibility changed. Choose bodies and compute again.': 'Видимость тел изменилась. Выберите тела и повторите расчёт.',
    'Interference volume': 'Объём пересечения', 'Coincident area': 'Площадь совпадения',
    'Cut Plane': 'Плоскость сечения', 'Origin planes': 'Плоскости начала координат',
    'Section offset': 'Смещение сечения', 'Angle X': 'Угол X', 'Angle Y': 'Угол Y',
    'Show Hatch': 'Показать штриховку', 'Section Color': 'Цвет сечения',
    'From Body': 'Как у тела', 'Custom Color': 'Свой цвет',
    'Select a planar face or a construction plane.': 'Выберите плоскую грань или вспомогательную плоскость.',
    'Adjust the cut or press OK to keep this analysis.': 'Настройте сечение или нажмите OK, чтобы сохранить его.',
    'Click to copy: {value}': 'Щёлкните, чтобы скопировать: {value}',
    'World XYZ': 'Мировые оси XYZ',
    'Coordinate System': 'Система координат',
    'XYZ Delta Coordinate System': 'Система координат для ΔXYZ',
    'The selected measurement coordinate system is unavailable.': 'Выбранная система координат недоступна.',
    'The selected measurement coordinate system is invalid.': 'Выбранная система координат некорректна.',
    'Secondary Units': 'Дополнительные единицы', 'XYZ Delta': 'Смещение XYZ',
    'Faces, Edges, Vertices, Profiles': 'Грани, рёбра, вершины, профили', 'Profile': 'Профиль',
    'Components': 'Компоненты', 'New Component': 'Создать компонент',
    'New Component…': 'Создать компонент…', 'Component name': 'Имя компонента',
    'New Child Component…': 'Создать дочерний компонент…', 'New Child Component': 'Дочерний компонент',
    'Component name (inside {parent})': 'Имя компонента (внутри «{parent}»)',
    'Include Child Components': 'Включить дочерние компоненты',
    'Pin': 'Закрепить', 'Unpin': 'Открепить', '{name} · Pinned': '{name} · Закреплён',
    'Component pinned in its current pose.': 'Компонент закреплён в текущем положении.',
    'Component unpinned.': 'Компонент откреплён.',
    'Pin Component': 'Закрепить компонент', 'Unpin Component': 'Открепить компонент',
    'Component pinned in its current pose.': 'Компонент закреплён в текущем положении.',
    'Component unpinned.': 'Компонент откреплён.',
    'Component fixed relative to its parent.': 'Компонент закреплён относительно родителя.',
    'Component released from its parent.': 'Привязка к родителю снята.',
    'Unground the child or move its parent instead.': 'Снимите привязку дочернего компонента или переместите родительский.',
    'Ground To Parent': 'Закрепить относительно родителя', 'Unground From Parent': 'Снять привязку к родителю',
    '{name} · Grounded to Parent': '{name} · Привязан к родителю',
    'Component fixed relative to its parent.': 'Компонент закреплён относительно родительского компонента.',
    'Component released from its parent.': 'Привязка к родительскому компоненту снята.',
    'Unpin the selected moving component before changing its placement.':
        'Открепите выбранный компонент, прежде чем менять его положение.',
    'Include the descendants and owned solids of the selected components. Unchecked: directly owned solids and children grounded to the selected components are locked.':
        'Включить дочерние компоненты и их тела. Без флажка фиксируются собственные тела и дочерние компоненты, закреплённые относительно выбранного родителя.',
    'Move to Component': 'Перенести в компонент', 'Move to Component…': 'Перенести в компонент…',
    'Root (unassigned bodies)': 'Корень (тела без компонента)',
    'Finish the active operation before creating a component.':
        'Завершите текущую операцию перед созданием компонента.',
    'Convert this solid to a parametric model before creating components.':
        'Перед созданием компонентов преобразуйте тело в параметрическую модель.',
    'Finish the active operation before transferring body ownership.':
        'Завершите текущую операцию перед переносом тел.',
    'Select a parametric solid body first.': 'Сначала выберите параметрическое тело.',
    'Create a component first.': 'Сначала создайте компонент.',
    'Select bodies with unique parametric identities. Ambiguous bodies cannot be transferred.':
        'Выберите тела с однозначным происхождением в истории. Неоднозначные тела нельзя перенести.',
    'Physical Material': 'Физический материал', 'Physical Material…': 'Физический материал…',
    'Activate Component': 'Активировать компонент', 'Activate Root': 'Активировать корень',
    'Root modeling context is active.': 'Активен корень проекта.',
    'The active component is no longer available.': 'Активный компонент больше недоступен.',
    'Active component: {name}. New primitives and Extrude New Body belong here.':
        'Активный компонент: {name}. Новые примитивы и тела выдавливания добавляются в него.',
    'Activate Root to use this command. Inside an active component, use primitives or Extrude New Body.':
        'Для этой команды активируйте корень. В активном компоненте доступны примитивы и выдавливание нового тела.',
    'The modeling context changed. Open the primitive command again.':
        'Контекст моделирования изменился. Откройте команду создания примитива снова.',
    'Component Properties': 'Свойства компонента', 'Solid bodies': 'Твёрдые тела',
    'Total solid volume': 'Суммарный объём тел',
    'Separate solid volumes are added; overlaps are counted for each body.':
        'Объёмы тел суммируются; пересечения учитываются для каждого тела.',
    'Mass is unavailable until every body has a physical material.':
        'Масса недоступна, пока материал не задан для каждого тела.',
    'This component has no assigned solid bodies.': 'Этому компоненту не назначено ни одного твёрдого тела.',
    'Component properties are unavailable at this Timeline state.':
        'Свойства компонента недоступны в этом состоянии истории.',
    'The selected component occurrence is unavailable.': 'Выбранный экземпляр компонента недоступен.',
    'Component properties are unavailable because body ownership is ambiguous.':
        'Свойства компонента недоступны: принадлежность тел неоднозначна.',
    'A component body has no valid solid volume.': 'У одного из тел компонента нет корректного объёма.',
    'Write recovery snapshots periodically': 'Периодически сохранять копии для восстановления',
    'Recovery interval (seconds)': 'Интервал восстановления (секунды)',
    'Applies to periodic recovery only. Manual and close/tab-switch recovery stay available.':
        'Только для периодических копий. Ручное сохранение копии и восстановление при закрытии или смене вкладки остаются доступны.',
    'Adaptive graphics while dragging the view': 'Адаптивная графика при перемещении вида',
    'Temporarily pauses anti-aliasing only when dragging is slow; full quality returns on release.':
        'При медленном перемещении вида сглаживание временно отключается и возвращается при отпускании мыши.',
    'Default modeling orientation (new projects)': 'Вертикальная ось в новых проектах',
    'Z up': 'Ось Z вверх', 'Y up': 'Ось Y вверх',
    'Body Properties': 'Свойства тела', 'Material name': 'Название материала',
    'Insert Mesh': 'Вставить сетку', 'Mesh Bodies': 'Сеточные тела',
    'Mesh files (*.stl *.obj *.3mf)': 'Сеточные файлы (*.stl *.obj *.3mf)', 'Mesh source units': 'Единицы исходной сетки',
    'From 3MF file': 'Из файла 3MF',
    'Mesh Properties': 'Свойства сетки', 'Mesh Properties…': 'Свойства сетки…',
    'Surface Bodies': 'Поверхностные тела', 'Offset Surface': 'Смещение поверхности',
    'Patch Surface': 'Поверхность по профилю',
    'Offset Cylindrical Surface': 'Сместить цилиндрическую поверхность',
    'Offset Cylindrical Surface…': 'Сместить цилиндрическую поверхность…',
    'Edit Cylindrical Offset…': 'Изменить цилиндрическое смещение…',
    'A positive distance follows the selected face normal, even on an inward-facing side. '
    'The exact angular and axial trims are retained; zero extracts an independent copy.':
        'Положительное расстояние откладывается по нормали выбранной грани, в том числе у внутренней поверхности. '
        'Угловые и осевые границы сохраняются точно. Нулевое смещение создаёт отдельную копию.',
    'Select one cylindrical side of the solid.': 'Выберите одну цилиндрическую боковую грань тела.',
    'The signed offset would collapse the cylindrical radius.': 'Смещение уничтожило бы радиус цилиндра.',
    'Exact cylindrical offset updated. The source was kept.':
        'Точное цилиндрическое смещение обновлено. Исходная поверхность сохранена.',
    'Patch Rectangle to Interior Point': 'Натянуть поверхность по внутренней точке',
    'Patch Rectangle to Two Interior Points': 'Натянуть поверхность по двум внутренним точкам',
    'Patch Rectangle to Two Interior Points…': 'Натянуть поверхность по двум внутренним точкам…',
    'Edit Two-Point Patch…': 'Изменить поверхность по двум точкам…',
    'First construction point': 'Первая точка построения', 'Second construction point': 'Вторая точка построения',
    'Choose two distinct named construction points for Patch.': 'Выберите две разные именованные точки построения.',
    'Fits a separate B-spline face to the four straight edges and two off-plane points. '
    'Both point distances are checked independently to 0.0001 mm. '
    'Their projections must be separated by at least 15% of the shorter side. '
    'The boundary stays unchanged; rails are not supported.':
        'Подбирается отдельная B-сплайн-поверхность по четырём прямым рёбрам и двум точкам вне плоскости. '
        'Отклонение каждой точки проверяется отдельно с допуском 0,0001 мм. '
        'Проекции точек должны отстоять друг от друга хотя бы на 15% короткой стороны. '
        'Контур сохраняется. Направляющие не поддерживаются.',
    'The two point projections must be at least 15% of the shorter side apart.':
        'Расстояние между проекциями двух точек должно быть не меньше 15% короткой стороны.',
    'At least one selected point misses the trimmed patch by more than 0.0001 mm.':
        'Отклонение хотя бы одной точки от подогнанной поверхности превышает 0,0001 мм.',
    'Two-Point Patch updated. Measured point deviations: {first:.6g} mm and '
    '{second:.6g} mm (maximum allowed 0.0001 mm).':
        'Поверхность по двум точкам обновлена. Измеренные отклонения: {first:.6g} мм и '
        '{second:.6g} мм (допуск 0,0001 мм).',
    'Patch Rectangle to Interior Point…': 'Натянуть поверхность по внутренней точке…',
    'Edit Point Patch…': 'Изменить поверхность по точке…',
    'Boundary surface': 'Граничная поверхность',
    'Select an interior construction point': 'Выберите внутреннюю точку построения',
    'Fits a separate B-spline face to the four straight edges and one '
    'off-plane point. The boundary stays unchanged. The verified fitting '
    'tolerance is 0.0001 mm; other boundaries and rails are not supported.':
        'Подбирается отдельная B-сплайн-поверхность по четырём прямым рёбрам и одной точке вне плоскости. '
        'Контур сохраняется. Проверяемый допуск подгонки — 0,0001 мм. Другие контуры и направляющие не поддерживаются.',
    'Create a construction point before running Point Patch.':
        'Сначала создайте точку построения.',
    'The projected construction point must lie inside the middle 80% of the rectangle.':
        'Проекция точки построения должна попасть в центральные 80% прямоугольника.',
    'Set the construction point at least 0.01 mm off the plane and at most one quarter of the shorter side.':
        'Отнесите точку от плоскости не менее чем на 0,01 мм и не более чем на четверть короткой стороны.',
    'The fitted patch did not meet the verified 0.0001 mm boundary and point tolerance.':
        'Подогнанная поверхность не уложилась в допуск 0,0001 мм по контуру и точке.',
    'Point Patch updated. The rectangular boundary and the construction point were kept.':
        'Поверхность по точке обновлена. Исходный прямоугольник и точка построения сохранены.',
    'Patch Boundary Edges': 'Поверхность по граничным рёбрам',
    'Replace Patch Boundary from Selected Edges': 'Заменить контур выбранными рёбрами',
    'Select the straight edges of one closed planar boundary on a solid body.':
        'Выберите прямые рёбра одного замкнутого плоского контура на твёрдом теле.',
    'Select 3–64 straight solid edges for one closed planar Patch boundary.':
        'Выберите от 3 до 64 прямых рёбер одного замкнутого плоского контура.',
    'The selected Patch edges must share one unambiguous solid body.':
        'Все выбранные рёбра должны принадлежать одному и тому же твёрдому телу.',
    'The Patch boundary has an open end or branch; select a single closed loop.':
        'Контур разомкнут или разветвлён. Выберите один замкнутый контур.',
    'The Patch boundary must be one connected loop, not multiple loops.':
        'Выберите один связный контур вместо нескольких.',
    'The selected Patch boundary edges must be coplanar.':
        'Выбранные рёбра должны лежать в одной плоскости.',
    'The Patch boundary is invalid, degenerate, or self-intersecting.':
        'Контур некорректен, вырожден или пересекает сам себя.',
    'To reselect a Patch boundary, show its original solid result.':
        'Чтобы заменить контур, вернитесь к исходному состоянию твёрдого тела.',
    'Exact planar Patch updated. The source solid was not changed.':
        'Точная плоская поверхность обновлена. Исходное тело не изменено.',
    'Extrude Surface': 'Выдавить поверхность',
    'Revolve Surface': 'Поверхность вращения',
    'Sweep Surface': 'Поверхность по траектории',
    'Sweep Surface Along Circular Arc': 'Поверхность по дуге окружности',
    'Edit Circular Surface Sweep…': 'Изменить поверхность по дуге…',
    'Axial section': 'Осевое сечение', 'Circular arc path': 'Круговая траектория',
    'Select a straight section, then Shift-click a circular arc from another saved sketch.':
        'Выберите прямой отрезок, затем щёлкните с Shift по дуге окружности из другого сохранённого эскиза.',
    'A straight section parallel to the arc axis sweeps from their shared endpoint, '
    'along one circular arc up to 180°. The result is a cylindrical face, not a solid.':
        'Прямой отрезок, параллельный оси дуги, движется от общей конечной точки по дуге до 180°. '
        'Получится цилиндрическая грань, а не твёрдое тело.',
    'To replace the arc, preselect another circular arc before opening Edit.':
        'Чтобы заменить траекторию, выберите другую дугу окружности перед открытием редактора.',
    'The selected straight section must be parallel to the arc axis.':
        'Выбранный отрезок должен быть параллелен оси дуги.',
    'Exactly one arc endpoint must coincide with an endpoint of the straight section.':
        'Ровно один конец дуги должен совпадать с концом отрезка.',
    'Exact cylindrical Sweep updated. Both source sketches were kept.':
        'Точная цилиндрическая поверхность обновлена. Оба исходных эскиза сохранены.',
    'Loft Surface': 'Поверхность по сечениям',
    'Edit Loft Surface…': 'Изменить поверхность по сечениям…',
    'Select a straight segment, then Shift-click a second one from another saved sketch.':
        'Выберите отрезок, затем щёлкните с Shift по второму отрезку из другого сохранённого эскиза.',
    'Create one ruled surface between two straight sections on distinct parallel sketch planes. '
    'The endpoints are matched without twisting.':
        'Создаётся одна линейчатая поверхность между отрезками в разных параллельных плоскостях. '
        'Концы сопоставляются без скручивания.',
    'To replace the second section, preselect another straight segment before opening Edit.':
        'Чтобы заменить второе сечение, выберите другой отрезок перед открытием редактора.',
    'First section': 'Первое сечение', 'Second section': 'Второе сечение',
    'Current section': 'Текущее сечение', 'Replacement section': 'Новое сечение',
    'Surface Loft currently needs two distinct parallel sketch planes.':
        'Для поверхности по сечениям нужны две разные параллельные плоскости.',
    'The section endpoints are ambiguously paired. Avoid perpendicular sections.':
        'Концы сечений нельзя сопоставить однозначно. Не выбирайте перпендикулярные отрезки.',
    'Exact ruled Loft updated. Both source sketches were kept.':
        'Точная линейчатая поверхность обновлена. Оба исходных эскиза сохранены.',
    'Edit Sweep Surface…': 'Изменить поверхность по траектории…',
    'Select an open sketch segment, then Shift-click a straight path from another saved sketch.':
        'Выберите открытый сегмент, затем щёлкните с Shift по прямой траектории в другом сохранённом эскизе.',
    'The surface follows the straight path starting at the shared endpoint, '
    'without rotating or shifting the profile.':
        'Поверхность проходит по прямой от общего конца, без поворота и смещения профиля.',
    'To replace the path, preselect a different straight segment before opening Edit.':
        'Чтобы заменить траекторию, выберите другой отрезок перед открытием редактора.',
    'Current path': 'Текущая траектория', 'Replacement path': 'Новая траектория',
    'Exactly one path endpoint must coincide with an endpoint of the open profile.':
        'Ровно один конец траектории должен совпадать с концом открытого профиля.',
    'For a circular arc profile, the straight path must be normal to the sketch.':
        'Для дуги траектория должна быть перпендикулярна плоскости эскиза.',
    'Exact swept surface updated. Both source sketches were kept.':
        'Точная поверхность по траектории обновлена. Оба эскиза сохранены.',
    'Edit Revolve Surface…': 'Изменить поверхность вращения…',
    'Select one saved straight sketch segment, then Shift-click one visible construction axis.':
        'Выберите один отрезок сохранённого эскиза, затем щёлкните по видимой оси построения с Shift.',
    'Enter a signed angle in degrees, not zero or a full turn. '
    'The segment and axis must be coplanar without touching.':
        'Введите угол со знаком в градусах, отличный от нуля и полного оборота. '
        'Отрезок должен лежать в одной плоскости с осью и не касаться её.',
    'Surface Revolve needs a non-zero signed angle smaller than 360°.':
        'Угол вращения должен быть ненулевым и меньше 360° по модулю.',
    'Exact revolved surface updated. The sketch and axis were not changed.':
        'Точная поверхность вращения обновлена. Эскиз и ось не изменены.',
    'Edit Extrude Surface…': 'Изменить выдавливание поверхности…',
    'Select exactly one visible line segment or circular arc from a saved planar sketch.':
        'Выберите один видимый отрезок или дугу окружности в сохранённом плоском эскизе.',
    'Select one open non-construction line segment or circular arc.':
        'Выберите один открытый отрезок или дугу окружности, не являющиеся вспомогательными.',
    'The source sketch segment is missing or ambiguous after rebuild.':
        'Исходный сегмент не найден или неоднозначен после перестроения.',
    'Positive distance follows the sketch normal; use a negative distance for the opposite side. '
    'This creates a surface from one line segment or circular arc, not a solid.':
        'Положительное расстояние откладывается по нормали эскиза, отрицательное — в обратную сторону. '
        'Из одного отрезка или дуги создаётся поверхность, а не твёрдое тело.',
    'Surface Extrude distance must be finite and non-zero.':
        'Расстояние выдавливания должно быть конечным и ненулевым.',
    'Exact surface updated. The sketch was not changed.':
        'Точная поверхность обновлена. Эскиз не изменён.',
    'Select exactly one visible profile from a saved planar sketch.':
        'Выберите один видимый профиль сохранённого плоского эскиза.',
    'The source profile is missing or ambiguous after rebuild.':
        'Исходный профиль не найден или неоднозначен после перестроения.',
    'Patch created an exact planar surface. The sketch was not changed.':
        'Создана точная плоская поверхность. Эскиз не изменён.',
    'Thicken Cylindrical Surface': 'Придать толщину цилиндрической поверхности',
    'One Side follows the normal with a signed thickness. Symmetric uses half the positive total thickness on each side. Cut uses One Side on one selected solid and previews what remains.':
        'В одностороннем режиме знак задаёт направление по нормали. В симметричном режиме с каждой стороны откладывается половина положительной толщины. Вырезание действует односторонне на одно выбранное тело; предпросмотр показывает, что останется.',
    'Cylindrical Thicken Cut requires exactly one identified solid target.':
        'Для вырезания цилиндрической стенкой выберите одно конкретное твёрдое тело.',
    'Symmetric Cylindrical Thicken needs a positive total thickness greater than 0.000001 mm.':
        'Для симметричного режима введите полную толщину больше 0,000001 мм.',
    'The total thickness would collapse the inner cylindrical radius.':
        'При такой полной толщине внутренний радиус трубы исчезнет.',
    'Cylindrical Thicken requires a complete 360° side, not a sector.':
        'Для придания толщины нужна полная боковая поверхность цилиндра (360°), а не сектор.',
    'Cylindrical Thicken requires a finite non-zero signed thickness greater than 0.000001 mm.':
        'Введите конечную толщину больше 0,000001 мм по модулю.',
    'The signed thickness would collapse the cylindrical radius or the tube wall.':
        'При такой толщине исчезнет радиус цилиндра или стенка трубы.',
    'Symmetric Cylindrical Thicken supports only New Body.':
        'Симметричная толщина цилиндра доступна только для создания нового тела.',
    'Cylindrical Thicken supports only one-sided New Body.':
        'Для цилиндрической поверхности доступно только одностороннее создание нового тела.',
    'Thicken created a separate tubular solid. The source surface was not changed.':
        'Создано отдельное трубчатое тело. Исходная поверхность не изменилась.',
    'Thicken…': 'Придать толщину…', 'Thicken Surface': 'Придать толщину поверхности',
    'Untrim All Internal Holes…': 'Убрать все внутренние отверстия…',
    'Restore Outer Trim as Copy': 'Восстановить наружный контур отдельной копией',
    'Restore Outer Trim as Copy…': 'Восстановить наружный контур отдельной копией…',
    'Trimmed surface': 'Обрезанная поверхность', 'Finite original surface': 'Исходная ограниченная поверхность',
    'Restores the original finite outer boundary in the preview. '
    'Internal holes, the trimmed face, and the original are kept.':
        'Предпросмотр показывает восстановленный наружный контур исходной ограниченной поверхности. '
        'Внутренние отверстия, обрезанная грань и исходник сохраняются.',
    'Original finite outer boundary restored as a separate surface.':
        'Исходный наружный контур восстановлен на отдельной поверхности.',
    'The outer boundary was not reduced. Use the internal-hole operation for holes.':
        'Наружный контур не был уменьшен. Для отверстий выберите операцию внутренних отверстий.',
    'The internal holes changed; outer-only restoration would be ambiguous.':
        'Внутренние отверстия изменились, однозначно восстановить только наружный контур нельзя.',
    'Trim Planar Surface as Copy': 'Обрезать плоскую поверхность в копию',
    'Split Rectangular Surface by Strip': 'Разделить прямоугольную поверхность полосой',
    'Split Rectangular Surface by Strip…': 'Разделить прямоугольную поверхность полосой…',
    'Split Trim Near': 'Обрезка: ближняя часть', 'Split Trim Far': 'Обрезка: дальняя часть',
    'Remove strip profile': 'Профиль удаляемой полосы',
    'Remove the crossing strip and create two separate exact rectangular '
    'surfaces shown in the preview. The source surface and strip sketch are kept.':
        'Удаляется проходящая насквозь полоса. Два прямоугольника из предпросмотра создаются отдельными '
        'точными поверхностями. Исходная поверхность и эскиз полосы сохраняются.',
    'Choose a rectangular strip crossing two opposite sides and leaving two rectangular pieces.':
        'Выберите прямоугольную полосу, которая пересекает две противоположные стороны и оставляет две прямоугольные части.',
    'Two exact rectangular surfaces were created. The original surface and sketch were kept.':
        'Созданы две точные прямоугольные поверхности. Исходная поверхность и эскиз сохранены.',
    'Extend Cylindrical Surface': 'Удлинить цилиндрическую поверхность',
    'Extend Cylindrical Surface…': 'Удлинить цилиндрическую поверхность…',
    'Edit Cylindrical Extension…': 'Изменить удлинение цилиндра…',
    'Choose a circular rim and extend it outward along the cylinder axis. The radius and opposite rim stay fixed. The original surface stays unchanged.':
        'Выберите круглое торцевое ребро и продлите его наружу вдоль оси цилиндра. Радиус и противоположное ребро не изменятся. Исходная поверхность сохранится.',
    'Select a circular rim': 'Выберите круглое торцевое ребро',
    'Circular rim': 'Круглое торцевое ребро',
    'Rim {index} at ({point})': 'Торец {index}, центр ({point})',
    'Choose one of the two actual circular rims.': 'Выберите одно из двух круглых торцевых рёбер.',
    'Cylindrical Extend requires one exact cylindrical side surface.': 'Нужна точная боковая поверхность цилиндра.',
    'Cylindrical Extend requires a complete 360° side, not a sector.': 'Нужна полная боковая поверхность цилиндра (360°), не сектор.',
    'Cylindrical Extend needs a positive outward distance greater than 0.000001 mm.':
        'Введите длину удлинения наружу больше 0,000001 мм.',
    'Exact cylindrical extension updated. The original surface was kept.': 'Цилиндрическая поверхность удлинена. Исходная поверхность сохранена.',
    'Extend Rectangular Surface': 'Удлинить прямоугольную поверхность',
    'Extend Two Opposite Edges': 'Удлинить по двум противоположным рёбрам',
    'Extend Two Opposite Edges…': 'Удлинить по двум противоположным рёбрам…',
    'Edit Opposite Edge Extension…': 'Изменить удлинение по двум рёбрам…',
    'First outward distance': 'Первое расстояние наружу', 'Second outward distance': 'Второе расстояние наружу',
    'Select two opposite outer edges.': 'Выберите два противоположных наружных ребра.',
    'Choose two opposite edges. Adjacent or duplicate edges are not supported.':
        'Выберите два противоположных ребра. Смежные или повторные рёбра не поддерживаются.',
    'Move two opposite straight edges outward by their own distances. '
    'One separate rectangle is created on the same plane; the source is kept.':
        'Два противоположных прямых ребра смещаются наружу на свои расстояния. '
        'На той же плоскости создаётся отдельный прямоугольник; исходник сохраняется.',
    'Both opposite edges extended. The original surface was kept.':
        'Оба противоположных ребра удлинены. Исходная поверхность сохранена.',
    'Stitch Planar Surfaces as Copy': 'Соединить плоские поверхности в копию',
    'Stitch Planar Surfaces as Copy…': 'Соединить плоские поверхности в копию…',
    'Edit Planar Stitch…': 'Изменить соединение поверхностей…',
    'Stitch Two Faces into an Open Shell': 'Сшить две грани в открытую оболочку',
    'Stitch Two Faces into an Open Shell…': 'Сшить две грани в открытую оболочку…',
    'Edit Open Shell Stitch…': 'Изменить сшивку открытой оболочки…',
    'Stitch Two Faces with Gap Tolerance': 'Сшить две грани с допуском на зазор',
    'Stitch Two Faces with Gap Tolerance…': 'Сшить две грани с допуском на зазор…',
    'Edit Tolerant Stitch…': 'Изменить сшивку с допуском…',
    'Maximum gap': 'Максимальный зазор',
    'Select second surface': 'Выберите вторую поверхность',
    'First outer edge': 'Первое наружное ребро', 'Second outer edge': 'Второе наружное ребро',
    'Choose two full edges of perpendicular rectangles. No geometry is moved '
    'or filled. The open shell has a tolerant seam, not a watertight joint. '
    'OCC topology tolerance is reported separately and may not exceed 110% of the chosen maximum gap.':
        'Выберите два полных ребра перпендикулярных прямоугольников. Геометрия не смещается, зазор '
        'не заполняется. Получится открытая оболочка, не герметичное соединение. Топологический допуск OCC '
        'показывается отдельно и не может превышать 110% заданного максимального зазора.',
    'Measured gap: {gap:.6g} mm; verified geometric seam deviation: {deviation:.6g} mm; '
    'OCC topology tolerance: {native:.6g} mm.':
        'Измеренный зазор: {gap:.6g} мм; проверенное отклонение геометрии шва: {deviation:.6g} мм; '
        'топологический допуск OCC: {native:.6g} мм.',
    'Select one complete outer edge on each surface.': 'Выберите по одному полному наружному ребру каждой поверхности.',
    'The maximum gap must be between 0.0001 and 0.1 mm.': 'Задайте максимальный зазор от 0,0001 до 0,1 мм.',
    'Stitch Six Rectangles into a Solid': 'Сшить шесть прямоугольников в твёрдое тело',
    'Stitch Six Rectangles into a Solid…': 'Сшить шесть прямоугольников в твёрдое тело…',
    'Choose exactly five additional rectangular surfaces.': 'Выберите ровно пять дополнительных прямоугольных поверхностей.',
    'Choose the first rectangular surface in the Browser.': 'Выберите первую прямоугольную поверхность в браузере.',
    'Fit Hollow Tube': 'Восстановить полую трубу',
    'Fit Hollow Tube…': 'Восстановить полую трубу…',
    'Fit a tapered tube': 'Восстановить коническую трубу',
    'Maximum surface deviation': 'Предельное отклонение поверхности',
    'Verified surface deviation bound: {value:.6g} {unit}.': 'Проверенная верхняя граница отклонения: {value:.6g} {unit}.',
    'Stitch Convex Planar Solid': 'Сшить выпуклое тело из плоских граней',
    'Stitch Convex Planar Solid…': 'Сшить выпуклое тело из плоских граней…',
    'Stitch Capped Rotational Solid': 'Сшить тело вращения с торцами',
    'Stitch Capped Rotational Solid…': 'Сшить тело вращения с торцами…',
    'Not enough earlier supported surfaces to stitch a solid.': 'Недостаточно подходящих поверхностей до этой операции.',
    'Section Drawing View': 'Разрез чертежа',
    'Section Drawing View…': 'Разрез чертежа…',
    'Detail Drawing View': 'Выносной вид',
    'Detail Drawing View…': 'Выносной вид…',
    'Export Drawing SVG': 'Экспорт чертежа в SVG',
    'Export Drawing SVG…': 'Экспорт чертежа в SVG…',
    'Update Drawing': 'Обновить чертёж',
    'Mean curvature': 'Средняя кривизна',
    'Ctrl-click a planar support and one straight edge, construction axis, or sketch curve lying in it.':
        'Удерживая Ctrl, выберите опорную плоскость и лежащее в ней прямое ребро, ось или линию эскиза.',
    'Solid Sweep…': 'Свип тела…', 'Linear Solid Sweep': 'Линейный свип тела',
    'Spherical Solid Sweep': 'Свип шара', 'Path fraction': 'Доля длины траектории',
    'Reverse path': 'Обратить направление траектории', 'Tool orientation': 'Ориентация тела',
    'Keep the initial orientation': 'Сохранить исходную ориентацию',
    'Align local {axis} with path': 'Совместить локальную ось {axis} с траекторией',
    'Full Extents': 'По полному габариту тела', 'Perpendicular to Path': 'Перпендикулярно траектории',
    'Closed spherical sweep uses the full circle.': 'Замкнутый свип шара использует всю окружность.',
    'Select a convex solid and a straight path, or a sphere and a line or circular arc.':
        'Выберите выпуклое тело и прямую траекторию либо шар и прямую или круговую дугу.',
    'Sweep a complete sphere along a line or a circular arc up to 180°. The original body is kept.':
        'Свип шара вдоль прямой или круговой дуги до 180°. Исходное тело сохраняется.',
    'Sweep a convex planar solid along a straight path. The original body is kept.':
        'Свип выпуклого тела с плоскими гранями вдоль прямой. Исходное тело сохраняется.',
    'The source model changed. Reopen the Solid Sweep tool.': 'Исходная модель изменилась. Откройте свип заново.',
    'Offset Conical Surface': 'Смещение конической поверхности',
    'Offset Conical Surface…': 'Сместить коническую поверхность…',
    'Edit Conical Offset…': 'Редактировать смещение конуса…',
    'Select one conical side of the solid.': 'Выберите одну коническую сторону тела.',
    'Choose one conical side without holes or caps.': 'Выберите коническую сторону без отверстий и торцов.',
    'Conical Offset needs finite trims away from the apex.': 'Границы конической поверхности должны быть вдали от вершины.',
    'This offset would collapse a rim at the apex.': 'При таком смещении одна из кромок схлопнется в вершину.',
    'Offset the conical side along its normal. The two circular rims and any straight generator boundaries stay exact. The source surface or solid is kept.':
        'Сместите коническую сторону по нормали. Обе круговые кромки и прямые образующие сохранятся точно. Исходная геометрия не изменится.',
    'Exact conical offset updated. The source was kept.': 'Точное смещение конуса сохранено. Исходная геометрия не изменена.',
    'Click an open solid edge or a complete circular edge.': 'Выберите открытое ребро тела или полную круглую кромку.',
    'Create a sketch path or select an open or circular edge of a solid first.':
        'Создайте путь в эскизе или выберите открытое либо круглое ребро тела.',
    'Choose a complete circular edge for a closed solid Pipe path.':
        'Для замкнутого пути трубы выберите полную круглую кромку тела.',
    'The solid circle has no stable seam to start the Pipe.': 'На окружности нет однозначного начала трубы.',
    'The solid circle seam changed. Select the circle again.': 'Начало трубы изменилось. Выберите окружность заново.',
    'The saved Pipe direction changed. Select the circle again.': 'Направление трубы изменилось. Выберите окружность заново.',
    'Closed circle': 'Замкнутая окружность',
    'Closed Pattern on Path needs one complete sketch circle.':
        'Для массива по замкнутому пути выберите одну полную окружность эскиза.',
    'Choose a named sketch containing one open chain or one complete circle.':
        'Выберите именованный эскиз с одной открытой цепочкой или полной окружностью.',
    'Extent and Spacing must stop short of a full lap. Use Full path for a complete circle.':
        'Размах и шаг должны укладываться в неполный оборот. Для полного круга выберите «Весь путь».',
    'Drawing Dimensions…': 'Размеры чертежа…',
    'Drawing Dimensions': 'Размеры чертежа', 'Drawing dimensions saved.': 'Размеры чертежа сохранены.',
    'Visible circular edge': 'Видимая окружность или дуга',
    'Arc at ({x:.5g}, {y:.5g}), R{radius:.5g} mm, {start:.1f}° + {span:.1f}°':
        'Дуга с центром ({x:.5g}, {y:.5g}), R{radius:.5g} мм, {start:.1f}° + {span:.1f}°',
    'Saved curve unavailable': 'Сохранённая кривая недоступна',
    'The saved curve moved, disappeared, or became ambiguous. Select it again.':
        'Сохранённая кривая сместилась, исчезла или стала неоднозначной. Выберите её заново.',
    'The saved arc moved, disappeared, or became ambiguous. Select it again.':
        'Сохранённая дуга сместилась, исчезла или стала неоднозначной. Выберите её заново.',
    'Choose an arc in the original view and a valid leader angle.':
        'Выберите дугу на исходном виде и допустимый угол выноски.',
    'The radius leader must meet the visible arc.': 'Выноска радиуса должна касаться видимой части дуги.',

    'Circular dimension': 'Размер окружности', 'Leader angle': 'Угол выноски',
    'Circle at ({x:.5g}, {y:.5g}), ⌀{diameter:.5g} mm':
        'Окружность с центром ({x:.5g}, {y:.5g}), ⌀{diameter:.5g} мм',
    'Saved circle unavailable': 'Сохранённая окружность недоступна',
    'Invalid circular drawing dimension settings.': 'Недопустимые параметры размера окружности.',
    'Choose a circle in the original view, a radius or diameter, and a valid leader angle.':
        'Выберите окружность на исходном виде, радиус или диаметр и допустимый угол выноски.',
    'The saved circular edge moved, disappeared, or became ambiguous. Select it again.':
        'Кромка переместилась, исчезла или больше не определяется однозначно. Выберите её заново.',
    'Increase the drawing scale to dimension this circular edge.':
        'Увеличьте масштаб вида, чтобы проставить размер этой окружности.',
    'Overall Drawing Dimensions…': 'Габаритные размеры чертежа…',
    'Overall Drawing Dimensions': 'Габаритные размеры чертежа',
    'Overall width': 'Габаритная ширина', 'Overall height': 'Габаритная высота',
    'Paper offset': 'Отступ на листе', 'Overall drawing dimensions saved.': 'Габаритные размеры сохранены.',
    'The overall dimensions do not fit inside the printable area.':
        'Габаритные размеры не помещаются в области печати.',
    'An overall dimension overlaps a dependent view. Choose another side or offset.':
        'Габаритный размер перекрывает связанный вид. Выберите другую сторону или отступ.',
    'Resolve the overall dimensions before exporting the drawing.':
        'Исправьте габаритные размеры перед экспортом чертежа.',
    'Drawing From Design…': 'Чертёж по модели…',
    'Projected Drawing View…': 'Проекционный вид чертежа…',
    'Update Drawing Source…': 'Обновить исходную модель чертежа…',
    'Base Drawing View': 'Базовый вид чертежа',
    'Projected Drawing View': 'Проекционный вид чертежа',
    'Show hidden edges': 'Показывать скрытые рёбра',
    'Paper gap': 'Зазор на листе',
    'Closed Stitch requires exactly six distinct rectangular surface bodies.':
        'Для замкнутой сшивки нужны ровно шесть разных прямоугольных поверхностей.',
    'Choose five more rectangular surfaces. All twelve edges must meet '
    'exactly to enclose a rectangular volume. A separate solid is created '
    'only if the shell is watertight; all original surfaces are kept.':
        'Выберите ещё пять прямоугольных поверхностей. Все двенадцать рёбер должны точно совпадать попарно '
        'и замыкать прямоугольный объём. Отдельное твёрдое тело создаётся только из замкнутой оболочки. '
        'Исходные поверхности сохраняются.',
    'Every boundary edge must meet exactly one complete coincident edge without a gap.':
        'У каждого граничного ребра должна быть одна полностью совпадающая пара без зазора.',
    'Watertight stitched solid updated. All original surfaces were kept.':
        'Обновлено замкнутое сшитое твёрдое тело. Все исходные поверхности сохранены.',
    'Unstitch Faces as Copies': 'Разделить грани на отдельные копии',
    'Unstitch Faces as Copies…': 'Разделить грани на отдельные копии…',
    'Open shell': 'Открытая оболочка',
    'Select at least one sewn face.': 'Выберите хотя бы одну грань оболочки.',
    'Face {index}: {source}': 'Грань {index}: {source}',
    'Unstitch Face {index}': 'Отделённая грань {index}',
    'Choose one or both faces. Each selected face becomes a separate exact '
    'surface. The sewn shell and its originals are kept.':
        'Выберите одну или обе грани. Каждая выбранная грань станет отдельной точной поверхностью. '
        'Сшитая оболочка и её исходники сохраняются.',
    'Selected faces were extracted as separate exact surfaces. The shell was kept.':
        'Выбранные грани стали отдельными точными поверхностями. Оболочка сохранена.',
    'Inspect Open Shell': 'Проверить открытую оболочку',
    'Inspect Open Shell…': 'Проверить открытую оболочку…',
    '{faces} faces, one shared seam, {edges} open boundary edges.':
        'Граней: {faces}. Один общий шов. Открытых граничных рёбер: {edges}.',
    'Unstitched Edges': 'Несшитые рёбра',
    '{count} unstitched edges.': 'Несшитых рёбер: {count}.',
    'Tolerant Stitch could not rebuild the shell.': 'Не удалось перестроить оболочку с заданным допуском.',
    'Show the shell to highlight its open edges.': 'Включите видимость оболочки, чтобы подсветить открытые рёбра.',
    'The two planar faces must be nonparallel and meet at one complete straight outer edge. '
    'This creates an open shell without filling gaps. Both originals are kept.':
        'Непараллельные плоские грани должны иметь одно общее прямое наружное ребро целиком. '
        'Создаётся открытая оболочка без заполнения зазоров. Исходники сохраняются.',
    'Open Shell Stitch needs two nonparallel planar faces. Use Planar Stitch for coplanar faces.':
        'Для открытой оболочки нужны две непараллельные плоские грани. Для граней в одной плоскости выберите плоское соединение.',
    'Stitch needs two distinct single-face surface bodies.': 'Выберите две разные поверхности, каждая из одной грани.',
    'Exact open shell updated. Both original surfaces were kept.':
        'Точная открытая оболочка обновлена. Обе исходные поверхности сохранены.',
    'First surface': 'Первая поверхность', 'Second surface': 'Вторая поверхность',
    'Select the second planar surface': 'Выберите вторую плоскую поверхность',
    'Select the second planar surface.': 'Выберите вторую плоскую поверхность.',
    'Both faces must be coplanar and share one complete straight outer edge. '
    'The result is one planar face, not a shell or solid. Both originals are kept.':
        'Грани должны лежать в одной плоскости и иметь одно общее прямое наружное ребро целиком. '
        'Получится отдельная плоская грань, а не оболочка или твёрдое тело. Исходники сохраняются.',
    'Choose the first planar surface in the Browser.': 'Выберите первую плоскую поверхность в браузере.',
    'Planar Stitch needs two distinct planar surface bodies.': 'Выберите две разные плоские поверхности.',
    'Planar Stitch requires both surfaces on the same plane.': 'Обе поверхности должны лежать в одной плоскости.',
    'The two surfaces must share exactly one complete straight outer edge.':
        'У поверхностей должно быть ровно одно общее прямое наружное ребро целиком.',
    'Planar Stitch cannot merge surfaces with overlapping interiors.':
        'Нельзя соединить поверхности, если их внутренние области перекрываются.',
    'Exact stitched planar copy updated. Both originals were kept.':
        'Точная копия соединённых поверхностей обновлена. Оба исходника сохранены.',
    'Extend Rectangular Surface…': 'Удлинить прямоугольную поверхность…',
    'Edit Surface Extension…': 'Изменить удлинение поверхности…',
    'Select an outer edge': 'Выберите наружное ребро',
    'Select an outer edge.': 'Выберите наружное ребро.',
    'Outer edge': 'Наружное ребро', 'Edge {index} at ({point})': 'Ребро {index} в точке ({point})',
    'Extends the highlighted outer edge outward in the surface plane. '
    'The result is a separate rectangular surface; hide the original to see it alone.':
        'Подсвеченное ребро смещается наружу в плоскости поверхности. '
        'Создаётся отдельный прямоугольник. Скрыть исходник можно в браузере.',
    'Show the source surface in the Browser before selecting an edge.':
        'Включите видимость исходной поверхности в браузере перед выбором ребра.',
    'Surface Extend currently requires a planar rectangle without holes.':
        'Удлинение пока поддерживает только плоский прямоугольник без отверстий.',
    'Surface Extend needs a finite positive outward distance.':
        'Задайте конечное положительное расстояние удлинения.',
    'Exact rectangular extension updated. The original surface was kept.':
        'Точный удлинённый прямоугольник обновлён. Исходная поверхность сохранена.',
    'Trim Planar Surface as Copy…': 'Обрезать плоскую поверхность в копию…',
    'Edit Planar Trim…': 'Изменить плоскую обрезку…',
    'Trim profile': 'Профиль обрезки',
    'Remove selected region': 'Удалить выбранную область',
    'Keep only the overlap': 'Оставить только пересечение',
    'Current region': 'Текущая область', 'Replacement region': 'Новая область',
    'Creates one separate planar face. Hide the original surface in the Browser to see the result without it.':
        'Создаётся отдельная плоская поверхность. Чтобы увидеть результат без исходника, скройте его в браузере.',
    'Planar trim copy updated. The original surface and sketch were kept.':
        'Копия поверхности обновлена. Исходные поверхность и эскиз сохранены.',
    'The selected sketch profile and surface must be coplanar.':
        'Профиль должен лежать в одной плоскости с поверхностью.',
    'The trim would leave no surface.': 'Обрезка не оставляет поверхности.',
    'The selected region does not trim the surface.': 'Выбранная область не обрезает поверхность.',
    'The trim would produce multiple results. Choose a region that leaves one face.':
        'Обрезка создаёт несколько частей. Выберите область, после обрезки которой останется одна грань.',
    'Untrim All Internal Holes': 'Убрать все внутренние отверстия',
    'Untrim/Internal Holes': 'Убрать внутренние отверстия',
    'Create a separate exact surface without its {count} internal trim loop(s)? '
    'The original surface and the outer boundary will be kept.':
        'Создать отдельную точную поверхность без внутренних контуров ({count})? '
        'Исходная поверхность и внешний контур сохранятся.',
    'Untrim created a separate surface. The original was not changed.':
        'Создана отдельная поверхность. Исходная не изменилась.',
    'The surface has no internal holes to untrim.': 'На поверхности нет внутренних отверстий.',
    'Untrim requires a valid planar surface body.': 'Для операции нужна корректная плоская поверхность.',
    'One Side (signed)': 'В одну сторону (со знаком)',
    'Symmetric (total thickness)': 'Симметрично (полная толщина)',
    'A negative one-sided thickness reverses the direction.':
        'Отрицательная толщина меняет направление односторонней операции.',
    'The source surface stays unchanged. Cut affects one solid and must leave it in one piece.':
        'Исходная поверхность не меняется. Вырез затрагивает только одно тело и не должен делить его на части.',
    'Thicken requires a planar surface body.': 'Выберите плоскую поверхность.',
    'Select one solid': 'Выберите одно твёрдое тело',
    'Choose one solid target for Thicken Cut.': 'Укажите одно твёрдое тело для выреза.',
    'Thicken cut only the selected solid. The source surface was not changed.':
        'Вырез применён только к выбранному телу. Исходная поверхность не изменилась.',
    'Thicken updated the separate solid. The source surface was not changed.':
        'Отдельное твёрдое тело обновлено. Исходная поверхность не изменена.',
    'Offset Surface…': 'Сместить поверхность…', 'Edit Offset Surface…': 'Изменить смещение поверхности…',
    'Positive offsets follow the face normal. Use zero to extract the same trimmed surface.':
        'Положительное смещение идёт вдоль нормали грани. Ноль создаёт копию поверхности без сдвига.',
    'Offset Surface requires a parametric source face.': 'Выберите грань параметрического тела.',
    'Choose a planar face of a parametric solid.': 'Выберите плоскую грань параметрического тела.',
    'The selected face does not have a unique body identity.':
        'Не удалось однозначно определить тело выбранной грани.',
    'The offset source is missing.': 'Не найдена исходная грань для смещения.',
    'The model changed while editing the surface.': 'Модель изменилась во время редактирования поверхности.',
    'Exact planar surface updated. The solid was not changed.':
        'Плоская поверхность обновлена. Твёрдое тело не изменено.',
    'Repair Mesh as Copy': 'Очистить копию сетки', 'Repair Mesh as Copy…': 'Очистить копию сетки…',
    'Create Cleaned Copy': 'Создать очищенную копию', 'Cleaned copy': 'Очищенная копия',
    'Exact duplicate vertices welded': 'Объединено совпадающих вершин',
    'Degenerate triangles removed': 'Удалено вырожденных треугольников',
    'Duplicate triangles removed': 'Удалено повторяющихся треугольников',
    'Unused vertices removed': 'Удалено неиспользуемых вершин',
    'Triangles: {before} → {after}': 'Треугольники: {before} → {after}',
    'The original will be unchanged. Turn on the hidden copy in Mesh Bodies to inspect it. '
    'Holes, self-intersections and inconsistent winding are not repaired.':
        'Оригинал не изменится. Чтобы посмотреть копию, включите её видимость в разделе «Сеточные тела». '
        'Отверстия, самопересечения и ошибки ориентации не исправляются.',
    'Cleanup would leave no triangles. The source was not changed.':
        'После очистки не осталось бы треугольников. Исходная сетка не изменена.',
    'No exact duplicates, degenerate triangles, or unused vertices to remove.':
        'Точных дубликатов, вырожденных треугольников и лишних вершин нет.',
    'The mesh collection changed. No cleaned copy was created.':
        'Список сеток изменился. Очищенная копия не создана.',
    'Cleaned copy added under Mesh Bodies. The source was not changed.':
        'Очищенная копия добавлена в «Сеточные тела». Исходная сетка не изменена.',
    'Triangles': 'Треугольники', 'Minimum corner (XYZ)': 'Минимальная точка (XYZ)',
    'Maximum corner (XYZ)': 'Максимальная точка (XYZ)',
    'Boundary edges': 'Граничные рёбра', 'Non-manifold edges': 'Рёбра с более чем двумя гранями',
    'Inconsistently oriented edges': 'Рёбра с несогласованной ориентацией',
    'Duplicate triangles': 'Повторяющиеся треугольники',
    'Degenerate triangles': 'Вырожденные треугольники',
    'Coincident vertices': 'Совпадающие вершины',
    'The mesh has issues or open boundaries. Open meshes can be intentional.':
        'У сетки есть замечания или открытые границы. Открытые сетки могут быть созданы намеренно.',
    'No issues found by these checks.': 'Выполненные проверки не выявили проблем.',
    'Read-only checks use vertex indices. Coincident vertices are not joined. Self-intersections are not checked.':
        'Проверяются индексы вершин. Совпадающие вершины не объединяются. Самопересечения не проверяются.',
    'Only 3MF geometry is imported, not colors or print settings.':
        'Из 3MF импортируется только геометрия, без цветов и настроек печати.',
    'Center in XY': 'Центрировать по XY', 'Move to Ground (Z = 0)': 'Опустить на плоскость (Z = 0)',
    'Inserted as a separate mesh, not a solid body.': 'Сетка вставляется отдельно от твёрдых тел.',
    'Inserted mesh: {name} ({count} triangles).': 'Сетка вставлена: {name}, треугольников: {count}.',
    'Density': 'Плотность', 'Surface Area': 'Площадь поверхности', 'Bounds': 'Габариты',
    'Remove Assignment': 'Снять назначение',
    'Selected bodies: {count}. Appearance is not changed.':
        'Будет применено к выбранным телам: {count}. Внешний вид не изменится.',
    'Select exactly one body.': 'Выберите ровно одно тело.',
    'Select at least one solid body.': 'Выберите хотя бы одно твёрдое тело.',
    'Enter a material name of up to 80 characters.': 'Введите название материала длиной до 80 символов.',
    'Enter a positive finite density in kg/m³.': 'Введите положительную конечную плотность в кг/м³.',
    'The model changed while assigning a material.': 'Модель изменилась во время назначения материала.',
    'Flat Pattern needs an active Edge Flange or Refold step.':
        'Для развёртки нужна активная краевая полка или операция обратного сгиба.',
    'Choose a regular DXF file, not a link or folder.': 'Выберите обычный файл DXF, а не ссылку или папку.',
    'The DXF destination changed. Review it and try again.': 'Файл DXF изменился. Проверьте его и попробуйте снова.',
    'Preserve circular and rectangular cutouts from the base sketch.':
        'Круглые и прямоугольные отверстия исходного эскиза сохраняются.',
    'Existing sheet cutouts must be complete circles or rectangles.':
        'Отверстия в исходном листе должны быть круглыми или прямоугольными.',
    'A base cutout is too close to the bend-end relief. Move the cutout or reduce the relief.':
        'Отверстие слишком близко к вырезу у конца сгиба. Переместите отверстие или уменьшите вырез.',
    'Hem': 'Подгиб кромки', 'Open Hem': 'Открытый подгиб', 'Rolled Hem': 'Закатанная кромка',
    'Hem gap': 'Зазор подгиба',
    'A rolled hem has no straight return to keep stationary.':
        'У закатанной кромки нет прямой полки, которую можно оставить неподвижной.',
    'The hem must end before the opposite edge.': 'Подгиб должен заканчиваться до противоположной кромки.',
    'Keep existing cutouts clear of the hem footprint.': 'Исходные отверстия не должны попадать под подгиб.',
    'Supported: one bend or hem on a rectangular sheet.': 'Поддерживается один сгиб или подгиб прямоугольного листа.',
    'Bézier Surface': 'Поверхность Безье', 'Bézier Surface…': 'Поверхность Безье…',
    'Pole heights': 'Высоты контрольных точек', 'U span': 'Размер по U', 'V span': 'Размер по V',
    'Sixteen heights on a rectangular XY grid. Rows run along V; columns run along U.':
        'Шестнадцать высот на прямоугольной сетке XY. Строки идут вдоль V, столбцы вдоль U.',
    'Create a cubic Bézier surface before choosing an interior rail.':
        'Сначала создайте кубическую поверхность Безье, затем выберите направляющую.',
    'Save Component As Mesh…': 'Сохранить компонент как сетку…',
    'Select one component at a time to export as mesh.': 'Выберите один компонент для экспорта сетки.',
    'The selected component has missing or ambiguous solid bodies.':
        'Не удалось однозначно определить тела выбранного компонента.',
    'Replace these existing mesh files?': 'Заменить эти файлы сетки?',
    'Exported {count} mesh file(s).': 'Файлов сетки экспортировано: {count}.',
    'Form': 'Форма', 'Create Form': 'Создать форму',
    'Edit Form Feature…': 'Редактировать операцию формы…',
    'Form feature': 'Операция формы', 'Return to Design': 'Вернуться к проектированию',
    'Create a Form feature before editing it.': 'Сначала создайте операцию формы.',
    'Bridge Form Planes…': 'Мост между плоскостями формы…',
    'Form Bridge': 'Мост формы',
    'Start Form Plane': 'Начальная плоскость формы',
    'End Form Plane': 'Конечная плоскость формы',
    'Bridge direction': 'Направление моста',
    'Finish Bridge': 'Создать мост',
    'Match different transverse station counts exactly': 'Точно согласовать разные поперечные сетки',
    'Bridge the end of one Form Plane to the start of another along +U or +V. Both source planes stay unchanged.': 'Соедините конец первой плоскости формы с началом второй вдоль +U или +V. Исходные поверхности не изменятся.',
    'Exact bridge with matched tangent planes at both seams.': 'Касательные плоскости совпадают на обоих швах.',
    'Open a root design with two active Form Planes.': 'Откройте корневую модель с двумя активными плоскостями формы.',
    'The end Form Plane is suppressed or blocked.': 'Конечная плоскость формы подавлена или недоступна.',
    'Choose two different earlier Form Planes for the bridge.': 'Выберите две разные плоскости формы из предыдущих шагов.',
    'Both Form Planes must use the same earlier support plane.': 'Обе плоскости формы должны использовать одну опорную плоскость.',
    'Bridge needs matching transverse stations or a common grid of at most eight spans.': 'Нужны совпадающие поперечные сетки или общая сетка не более чем из восьми пролётов.',
    'Bridge needs two uncreased Form Planes without local knots or in-plane cage edits.': 'Нужны две плоскости формы без складок, локальных узлов и сдвигов каркаса в плоскости.',
    'Form Bridge saved as an associative surface.': 'Мост сохранён как поверхность, связанная с обеими исходными формами.',
    'Form Plane…': 'Плоскость формы…', 'Form Box…': 'Параллелепипед формы…',
    'Form Plane': 'Плоскость формы', 'Form Box': 'Параллелепипед формы', 'Finish Form': 'Завершить форму',
    'Bend-end relief': 'Вырезы у концов сгиба',
    'Relief width': 'Ширина выреза', 'Relief depth': 'Глубина выреза',
    'Keep the entire hole clear of the bend-end relief.': 'Отверстие не должно пересекать вырез у конца сгиба.',
    'Unfold': 'Разогнуть', 'Refold': 'Согнуть обратно',
    'Obround Slot': 'Продолговатый паз', 'Overall slot length': 'Полная длина паза', 'Slot width': 'Ширина паза',
    'Enter valid dimensions for a round, rectangular, or slotted sheet cutout.':
        'Укажите допустимые размеры круглого, прямоугольного или продолговатого выреза.',
    'Slot length must be greater than its width. Use Round for a circle.':
        'Длина паза должна быть больше ширины. Для круглого выреза выберите «Круг».',
    'This change would break a later sheet operation.': 'Это изменение нарушит более позднюю операцию с листом.',
    'Cut Unfolded Sheet': 'Вырез в развёрнутом листе',
    'Stationary leg': 'Неподвижная полка', 'Straight flange': 'Прямая полка',
    'Select an active sheet-metal design.': 'Выберите активную модель листового металла.',
    'Unfold needs a supported Edge Flange.': 'Для разворачивания нужна поддерживаемая краевая полка.',
    'Open a sheet with Unfold first.': 'Сначала разогните лист.',
    'Supported: one straight bend on a rectangular sheet.':
        'Поддерживается один прямой сгиб прямоугольного листа.',
    'X runs from the far end of the base toward the bend; Y runs along the bend.':
        'Ось X идёт от дальнего края основания к сгибу, ось Y идёт вдоль сгиба.',
    'Return to the folded shape and carry straight-leg cutouts into it.':
        'Вернуть согнутую форму и перенести в неё вырезы на прямых полках.',
    'Select a component with solid bodies.': 'Выберите компонент с твёрдыми телами.',
    'Only independent native components can receive a physical material as a group.':
        'Назначить физический материал всем телам можно только у независимого компонента.',
    'Physical Material requires parametric bodies with unique identities.':
        'Физический материал можно назначить только параметрическим телам с уникальным идентификатором.',
    'Mass is unavailable until a physical material is assigned.':
        'Назначьте физический материал, чтобы рассчитать массу.',
    'Physical material updated. Appearance was not changed.':
        'Материал обновлён. Внешний вид не изменился.',
    'Show Snap Points': 'Показывать точки привязки',
    'Hold Ctrl to pin points; hold Shift to hide them temporarily.':
        'Удерживайте Ctrl, чтобы закрепить точки, или Shift, чтобы временно скрыть их.',
    'Selection {index}': 'Выбор {index}', 'Minimum Distance': 'Минимальное расстояние',
    'Length': 'Длина', 'Loop Length': 'Длина контуров', 'Area': 'Площадь', 'Volume': 'Объём',
    'Radius': 'Радиус', 'Diameter': 'Диаметр', 'Angle': 'Угол', 'Copy Measurements': 'Скопировать измерения',
    'Click visible model geometry to measure it.': 'Щёлкните по видимой геометрии модели.',
    'Choose a different object for the second selection.': 'Для второго выбора укажите другой объект.',
    'Select geometry in the canvas.': 'Укажите геометрию в сцене.',
    'Select a second object to measure distance or angle.': 'Укажите второй объект, чтобы измерить расстояние или угол.',
    'Object Visibility': 'Видимость объектов', 'Origins': 'Начала координат',
    'Construction': 'Вспомогательная геометрия', 'Camera': 'Камера',
    'Enter Full Screen': 'На весь экран', 'Exit Full Screen': 'Выйти из полноэкранного режима',
    'Show or hide this category without changing individual Browser visibility':
        'Показать или скрыть категорию, не меняя видимость отдельных объектов в дереве',
    'Effects': 'Эффекты', 'Anti-Aliasing': 'Сглаживание',
    'Advanced Transparency': 'Улучшенная прозрачность', 'Performance': 'Производительность',
    'Quality': 'Качество', 'Balanced': 'Сбалансированный', 'Custom': 'Свой режим',
    'New Named View…': 'Создать именованный вид…', 'Manage Named Views…': 'Управление именованными видами…',
    'Manage Named Views': 'Именованные виды', 'Find a named view': 'Найти именованный вид',
    'Activate View': 'Активировать вид', 'Update from Current View': 'Обновить из текущего вида',
    'Duplicate…': 'Дублировать…', 'Home View': 'Домашний вид',
    'Grid Settings': 'Параметры сетки', 'Grid Settings…': 'Параметры сетки…',
    'Adaptive': 'Адаптивная', 'Fixed': 'Фиксированная', 'Major Grid Spacing': 'Шаг крупных делений',
    'Subdivisions': 'Число подразделений', 'Sketch Snap Increment': 'Шаг привязки эскиза',
    'Sketch Snap Increment…': 'Шаг привязки эскиза…',
    'Use the default sketch increment': 'Использовать шаг из общих настроек',
    'More View Commands': 'Другие команды вида',
    'ViewCube Size': 'Размер куба навигации', 'Automatic': 'Автоматически',
    'Tiny': 'Очень маленький', 'Small': 'Маленький', 'Normal': 'Обычный', 'Large': 'Большой',
    'Compute All': 'Пересчитать всё',
    'Appearance': 'Оформление', 'Appearance…': 'Оформление…', 'In This Design': 'В этой модели',
    'Library': 'Библиотека', 'Search colors': 'Искать цвета', 'Apply to:': 'Применить к:',
    'Selection:': 'Выделение:', 'Bodies': 'Тела', 'Apply to Selection': 'Применить к выделению',
    'Reset': 'Сбросить', 'Done': 'Готово', 'Custom Appearance': 'Свой цвет',
    'Save Color to Design': 'Сохранить цвет в модели', 'Save Color to Design…': 'Сохранить цвет в модели…',
    'Edit Saved Color': 'Изменить сохранённый цвет', 'Edit Saved Color…': 'Изменить сохранённый цвет…',
    'Duplicate Appearance…': 'Дублировать образец…',
    'All Colors': 'Все цвета', 'Favorites': 'Избранное', 'Materials': 'Материалы',
    'Manage Materials': 'Управление материалами', 'Manage Materials…': 'Управление материалами…',
    'Choose Material': 'Выбор материала', 'Choose From Library…': 'Выбрать из библиотеки…',
    'Material library source': 'Источник материалов',
    'Reference Materials': 'Справочные материалы', 'My Materials': 'Мои материалы',
    'Search materials': 'Поиск материалов', 'Family': 'Группа',
    'Use Selected Material': 'Выбрать материал', 'Save Library': 'Сохранить библиотеку',
    'New Material…': 'Создать материал…', 'New Local Material': 'Новый локальный материал',
    'Duplicate Material…': 'Дублировать материал…',
    'Edit Material…': 'Изменить материал…', 'Edit Local Material': 'Изменение локального материала',
    'Remove Material': 'Удалить материал',
    'Elements': 'Элементы', 'Polymers': 'Полимеры', 'Local': 'Локальный',
    'Aluminum (element)': 'Алюминий (элемент)', 'Titanium (element)': 'Титан (элемент)',
    'Iron (element)': 'Железо (элемент)', 'Copper (element)': 'Медь (элемент)',
    'Zinc (element)': 'Цинк (элемент)', 'Polyethylene (PE)': 'Полиэтилен (ПЭ)',
    'Acrylic (PMMA)': 'Акрил (ПММА)', 'Polypropylene (PP)': 'Полипропилен (ПП)',
    'Local presets are copied into the model. Editing the library does not change existing assignments.':
        'Пресеты копируются в модель. Изменения библиотеки не затрагивают уже назначенные материалы.',
    'Reference densities are nominal estimates. Use your material data sheet for a specific grade.':
        'Плотности справочные. Для конкретной марки возьмите значение из её технического паспорта.',
    'A local material already has that name.': 'В библиотеке уже есть материал с таким названием.',
    'The local material library is invalid or full.': 'Локальная библиотека материалов повреждена или заполнена.',
    'The local material library changed. Reopen it before saving.':
        'Библиотека материалов изменилась. Откройте её заново перед сохранением.',
    'Could not save the local material library.': 'Не удалось сохранить локальную библиотеку материалов.',
    'No favorite appearances yet.': 'Избранных образцов пока нет.',
    'No colors match your search.': 'По этому запросу ничего не найдено.',
    'Copy to Favorites': 'Копировать в избранное',
    'Remove from Favorites': 'Убрать из избранного',
    'Removed from Favorites.': 'Удалено из избранного.',
    'A copy was saved to Favorites on this computer.': 'Копия сохранена в избранном на этом компьютере.',
    'Could not save appearance favorites.': 'Не удалось сохранить избранные образцы.',
    ' copy': ' копия',
    'Linked swatch: {name}': 'Связанный образец: {name}',
    'Inherited color': 'Наследуемый цвет',
    'Customize Surface Finish': 'Настроить поверхность',
    'Roughness:': 'Шероховатость:', 'Metalness:': 'Металличность:',
    'Roughness': 'Шероховатость', 'Metalness': 'Металличность',
    'Lower values give sharper highlights.': 'Меньше значение — резче блики.',
    'Higher values make the surface reflect light like metal.':
        'При большем значении свет отражается ближе к тому, как его отражает металл.',
    'Roughness {roughness}% · Metalness {metalness}%':
        'Шероховатость {roughness}% · Металличность {metalness}%',
    'An appearance finish requires a color.': 'Для настройки поверхности необходим цвет.',

    'Only bodies and faces linked to this swatch will change.':
        'Изменятся только тела и грани, связанные с этим образцом.',
    'That appearance swatch no longer exists.': 'Этот образец оформления больше не существует.',
    'Remove Saved Color': 'Удалить сохранённый цвет', 'Choose…': 'Выбрать…',
    'Also update bodies and faces using the previous color': 'Также перекрасить тела и грани с прежним цветом',
    'Select faces on the model, or drag a swatch onto a face. Ctrl-click toggles a face.':
        'Выберите грани на модели или перетащите цвет на грань. Ctrl+щелчок меняет выделение.',
    'Face {number}': 'Грань {number}', 'Faces: {count}': 'Грани: {count}', 'Bodies: {count}': 'Тела: {count}',
    'Face Appearance…': 'Оформление граней…',
    'Also clear individual face colors': 'Также сбросить собственные цвета граней',
    'Paint the whole body without keeping individual face colors.': 'Перекрасить тело, не сохраняя цвет отдельных граней.',
    'Restore the body color on selected faces': 'Вернуть выбранным граням цвет тела',
    'Select at least one face.': 'Выберите хотя бы одну грань.',
    'Select an unambiguous planar or cylindrical face on a modeled solid.':
        'Выберите однозначно определяемую плоскую или цилиндрическую грань параметрического тела.',
    'The selected faces already have this appearance.': 'У выбранных граней уже этот цвет.',
    'Select visible faces in the current view.': 'Выберите видимые грани в текущем виде.',
    'Set planar pattern…': 'Настроить рисунок…',
    'Remove pattern': 'Убрать рисунок',
    'Stripes': 'Полосы',
    'Grid pattern': 'Сетка',
    'Pattern': 'Рисунок',
    'This face is too large for the chosen pattern pitch. Increase the pitch.': 'Грань слишком большая для выбранного шага. Увеличьте шаг рисунка.',
    'Pattern pitch': 'Шаг рисунка',
    'Pattern angle': 'Угол рисунка',
    'Pattern contrast': 'Контраст рисунка',
    'Pattern preview. Select Done to keep it.': 'Предпросмотр рисунка. Нажмите «Готово», чтобы сохранить.',
    'Some saved patterns no longer match a flat face.': 'Некоторые рисунки больше не соответствуют плоским граням.',
    'Select an unambiguous flat face on a modeled solid.': 'Выберите однозначно определяемую плоскую грань тела.',
    'Apply a planar pattern to a flat face.': 'Рисунок можно нанести только на плоскую грань.',
    'Too many patterned faces.': 'Слишком много граней с рисунком.',
    'Too many planar pattern pixels. Increase pitch or reduce the number of patterned faces.': 'Увеличьте шаг или уменьшите число граней с рисунком.',
    'Face color preview. Select Done to keep it.': 'Предпросмотр цвета граней. Нажмите «Готово», чтобы сохранить.',
    'Saved color removed from the palette. Model appearance stays unchanged.':
        'Цвет удалён из палитры. Оформление модели не изменилось.',
    'Opacity Control': 'Непрозрачность', 'Custom Opacity': 'Своя непрозрачность',
    'Custom Opacity…': 'Своя непрозрачность…', 'Opacity (%)': 'Непрозрачность (%)',
    'Select bodies in the canvas or Browser. Ctrl-click to add or remove a body, or drag a swatch onto a body.':
        'Выберите тела на холсте или в дереве. Ctrl+щелчок меняет выделение. Цвет можно перетащить на тело.',
    'Change Parameters': 'Параметры модели', 'Add parameter': 'Добавить параметр', 'Remove selected': 'Удалить выбранное',
    'Create Components from Bodies': 'Создать компоненты из тел',
    'Remove selected bodies': 'Убрать выбранные тела',
    'Remove Component': 'Убрать компонент',
    'Remove Bodies': 'Убрать тела',
    'Remove Body': 'Убрать тело',
    'Remove': 'Убрать',
    'Local Component from External': 'Локальный компонент из внешнего',
    'The source file will not change. Undo restores the external link.': 'Файл источника не изменится. Ctrl+Z восстановит внешнюю связь.',
    'Keep the current geometry as a local component and stop updates from this file?': 'Сохранить текущую геометрию как локальный компонент и прекратить обновления из этого файла?',
    'Break Link': 'Разорвать связь',
    'Break External Link': 'Разрыв внешней связи',
    'Break Link…': 'Разорвать связь…',
    'Insert Derived Sketch': 'Вставить производный эскиз',
    'Insert Derived Sketch…': 'Вставить производный эскиз…',
    'Source sketch': 'Исходный эскиз',
    'Closed regions': 'Замкнутые области',
    'Profile area ({unit}²)': 'Площадь профилей ({unit}²)',
    '{count} sketches could not be linked by this version.': 'Эта версия не поддерживает часть эскизов: {count}.',
    'Link Selected Sketch': 'Связать выбранный эскиз',
    'Choose Derived Sketch Source': 'Выбрать исходник производного эскиза',
    'Choose Derived Sketch Revision': 'Выбрать редакцию исходного эскиза',
    'Review Derived Sketch Revision': 'Проверить редакцию производного эскиза',
    'Update Derived Sketch from File…': 'Обновить производный эскиз из файла…',
    'Break Derived Sketch Link': 'Разорвать связь эскиза',
    'Break Derived Sketch Link…': 'Разорвать связь эскиза…',
    'Detached Sketch Plane': 'Плоскость локального эскиза',
    'Activate Root in a parametric project before inserting a derived sketch.': 'Чтобы вставить производный эскиз, активируй корень параметрического проекта.',
    'Linked the selected sketch. Choose a closed region to extrude it.': 'Эскиз связан. Для выдавливания выбери замкнутую область.',
    'Region {index}: {old} → {new} {unit}²': 'Область {index}: {old} → {new} {unit}²',
    '{count} more changed regions': 'Других изменённых областей: {count}',
    'The sketch plane position or orientation changed.': 'Положение или ориентация плоскости эскиза изменились.',
    'Keep this as an editable local sketch and stop updating it from the source?': 'Оставить локальный редактируемый эскиз и отключить обновление из исходника?',
    'Dependent features keep their sketch. Undo restores the link. The source file is not edited.': 'Зависимые операции сохранят эскиз. Ctrl+Z вернёт связь. Исходник не изменится.',
    'Updated the derived sketch and its dependent operations.': 'Производный эскиз и зависимые операции обновлены.',
    'The sketch is now editable in this project.': 'Теперь эскиз можно редактировать в этом проекте.',
    'Derived sketches currently require finite literal coordinates and dimensions.': 'Для производных эскизов пока нужны числовые координаты и размеры без формул.',
    'Derived sketch plane axes must form an orthonormal frame.': 'Оси плоскости эскиза должны быть единичными и перпендикулярными.',
    'Derived sketches do not yet support projected, patterned or externally driven geometry.': 'Проекции, массивы и внешние зависимости в производных эскизах пока не поддерживаются.',
    'Derived sketch supports native lines, circular arcs and circles.': 'Производный эскиз поддерживает отрезки, дуги окружностей и окружности.',
    'This source sketch constraint is not supported by Derive.': 'Этот тип ограничения пока не поддерживается в производном эскизе.',
    'Derived sketches currently need unambiguous closed native profiles.': 'Пока нужны однозначно определяемые замкнутые профили.',
    'The derived sketch could not preserve exact profile identities.': 'Не удалось сохранить идентификаторы профилей.',
    'The derived sketch could not preserve exact profile geometry.': 'Не удалось сохранить точную геометрию профилей.',
    'The selected source revision does not contain the same eligible sketch identity.': 'В выбранной редакции не найден тот же связанный эскиз.',
    'Choose a saved parametric project with finished planar sketches.': 'Выбери сохранённый параметрический проект с завершёнными плоскими эскизами.',
    'Derived Sketch currently requires a source without components or other derived links.': 'Пока нужен исходник без компонентов и других производных связей.',
    'No eligible closed sketches with literal lines, arcs or circles were found.': 'Не найдено подходящих замкнутых эскизов с отрезками, дугами или окружностями и числовыми размерами.',
    'Choose an active linked derived sketch.': 'Выбери активный производный эскиз со связью.',
    'Choose a revision of the original Derived Sketch source.': 'Выбери редакцию исходного проекта эскиза.',
    'Source profile topology changed. Insert it separately so existing operations keep their profiles.': 'Контуры исходного эскиза изменились. Вставь редакцию отдельно, чтобы не заменить профили существующих операций.',
    'This sketch revision would invalidate a dependent Timeline operation.': 'Эта редакция эскиза нарушит зависимую операцию в истории.',
    'Break Link would invalidate a dependent operation.': 'Разрыв связи нарушит зависимую операцию.',
    'Break Link would change the existing solid geometry.': 'Разрыв связи изменил бы текущую геометрию тела.',
    'Derive': 'Производная геометрия',
    'Insert Derive': 'Вставить производную геометрию',
    'Insert Derive…': 'Вставить производную геометрию…',
    'Derive to New Design': 'Создать производный проект',
    'Derive to New Design…': 'Создать производный проект…',
    'Create Linked Design': 'Создать связанный проект',
    '{name} (Derived)': '{name} (производный)',
    'Save the active parametric source project before deriving to a new design.': 'Сначала сохрани активный параметрический проект.',
    'The active design differs from its saved source. Save or reload it before deriving.': 'Открытый проект отличается от сохранённого. Сохрани или открой его заново.',
    'The source file changed after selection. Open Derive again.': 'Исходник изменился после выбора. Открой команду заново.',
    'Opened a new unsaved design with {count} linked bodies.': 'Открыт новый несохранённый проект. Связанных тел: {count}.',
    'Local Derived Bodies': 'Локальные производные тела',
    'Choose Derive Source': 'Выбрать исходник для производных тел',
    'Choose Derive Source Revision': 'Выбрать редакцию исходника',
    'Source: {name} · revision {rev}': 'Исходник: {name} · редакция {rev}',
    'Check up to 16 bodies. Only checked geometry is linked, in its original coordinates.': 'Отметь до 16 тел. В проект попадут только выбранные тела, в исходных координатах.',
    'Source body': 'Исходное тело',
    'Size ({unit})': 'Размеры ({unit})',
    'Volume ({unit}³)': 'Объём ({unit}³)',
    'Pinned volume ({unit}³)': 'Текущий объём ({unit}³)',
    'New volume ({unit}³)': 'Новый объём ({unit}³)',
    'Link Selected Bodies': 'Связать выбранные тела',
    'Review Derived Body Revision': 'Проверить редакцию производных тел',
    '{name}\nPinned: {old} → reviewed: {new}': '{name}\nТекущая: {old} → выбранная: {new}',
    'Updates only the selected bodies in this project. The source file will not change.': 'Обновятся только связанные тела этого проекта. Исходный файл не изменится.',
    'Derive source: {name} · pinned {revision}': 'Исходник производного тела: {name} · редакция {revision}',
    'Update Derived Bodies from File…': 'Обновить производные тела из файла…',
    'Break Derive Link': 'Разорвать связь с исходником',
    'Break Derive Link…': 'Разорвать связь с исходником…',
    'Keep the derived solids as local bodies and stop receiving source revisions?': 'Оставить производные тела в проекте и отключить обновление из исходника?',
    'The source file and current geometry will not change. Undo restores the Derive link.': 'Геометрия и исходный файл не изменятся. Ctrl+Z вернёт связь.',
    'Activate Root in a parametric project before inserting derived bodies.': 'Для вставки активируй корень параметрического проекта.',
    'The project changed. Open the Derive command again.': 'Проект изменился. Открой команду заново.',
    'Inserted {count} linked derived bodies.': 'Вставлено связанных тел: {count}.',
    'Updated the selected derived bodies.': 'Производные тела обновлены.',
    'Derived bodies are local. The source file was not changed.': 'Производные тела стали локальными. Исходный файл не изменился.',
    'Select one to 16 unique bodies to derive.': 'Выбери от одного до 16 разных тел.',
    'The reviewed source is missing a selected body identity.': 'В выбранной редакции не найдено одно из связанных тел.',
    'Derive needs a saved parametric source with complete root solids.': 'Нужен сохранённый параметрический проект с корневыми твёрдыми телами.',
    'Derive currently accepts a source without components or other derived links.': 'Пока поддерживается исходник без компонентов и других производных связей.',
    'Resolve blocked source operations before deriving bodies.': 'Устрани ошибки операций в исходнике перед вставкой.',
    'The source must have one to 64 root bodies with unique persistent identities.': 'В исходнике должно быть от одного до 64 корневых тел с уникальными идентификаторами.',
    'The selected derived solids exceed the 4 MiB exact cache limit.': 'Данные выбранных тел превышают 4 МиБ.',
    'Choose an active linked Derive step.': 'Выбери активную операцию производной геометрии со связью.',
    'Choose a saved revision of the original Derive source.': 'Выбери сохранённую редакцию исходного проекта.',
    'The new source revision would invalidate a derived body or downstream Timeline step.': 'Новая редакция нарушит производное тело или зависимую операцию в истории.',
    'Breaking the Derive link could not preserve current geometry and Timeline.': 'Не удалось разорвать связь, сохранив геометрию и историю.',
    'Edit in Place…': 'Редактировать на месте…',
    'Motion Link': 'Связь движения',
    'Motion Link…': 'Связь движения…',
    'Motion Links': 'Связи движения',
    'Edit Motion Link': 'Редактировать связь движения',
    'Edit Motion Link…': 'Редактировать связь движения…',
    'Suppress Motion Link': 'Подавить связь движения',
    'Unsuppress Motion Link': 'Восстановить связь движения',
    'Suppressed Motion Link': 'Связь движения подавлена',
    'One Revolute and one Slider, linked in both directions.': 'Шарнир и ползун связаны в обоих направлениях.',
    'Link one Revolute and one independent Slider. The current positions are the reference; editing the ratio keeps them where they are.': 'Свяжи шарнир и независимый ползун. Текущие положения берутся за исходные; изменение отношения их не сдвигает.',
    'For this rotation': 'На этот угол',
    'Use this travel': 'Такой ход',
    'From this pose: +{angle}° means {distance} {units} of travel.': 'От текущего положения: +{angle}° соответствует ходу {distance} {units}.',
    'Motion Link saved without moving either component.': 'Связь движения сохранена без перемещения компонентов.',
    'Relationships': 'Связи',
    'Joints': 'Соединения',
    'Select Components': 'Выбрать компоненты',
    'Edit Joint…': 'Редактировать соединение…',
    'Suppress Joint': 'Подавить соединение',
    'Unsuppress Joint': 'Восстановить соединение',
    'Suppressed joint': 'Соединение подавлено',
    'Joint is unavailable': 'Соединение недоступно',
    'Participants: {names}': 'Участники: {names}',
    'The joint participants are not available in the current model.': 'Участники соединения недоступны в текущей модели.',
    'As-Built Rigid Joint': 'Жёсткое соединение по месту',
    'Animate Joint…': 'Анимировать соединение…',
    'Animate Joint': 'Анимация соединения',
    'Animate Linked Joints…': 'Анимировать связанные соединения…',
    'Animate Linked Joints': 'Анимация связанных соединений',
    'Preview both joints using the saved Motion Link and limits. The model will not change.':
        'Предпросмотр двух соединений с учётом сохранённой связи и пределов. Модель не изменится.',
    'Drive Revolute': 'Ведущее: вращательное',
    'Drive Slider': 'Ведущее: поступательное',
    'Preview range: {minimum} to {maximum}': 'Диапазон предпросмотра: от {minimum} до {maximum}',
    'Revolute: {angle}°\nSlider: {travel} {unit}': 'Поворот: {angle}°\nПеремещение: {travel} {unit}',
    'Playing linked motion.': 'Воспроизводится связанное движение.',
    'The linked joints have no shared motion range.': 'У связанных соединений нет общего диапазона движения.',
    'Select an active solved Motion Link for animation.': 'Выбери активную рассчитанную связь движения.',
    'Preview this joint only. Other joints and the saved position will not change.': 'Предпросмотр только этого соединения. Другие соединения и сохранённое положение не изменятся.',
    'All available motion': 'Все доступные движения',
    'Axial travel': 'Осевое перемещение',
    'Twist': 'Поворот',
    'Slot travel': 'Перемещение по пазу',
    'Pin rotation': 'Поворот штифта',
    'X travel': 'Перемещение по X',
    'Y travel': 'Перемещение по Y',
    'X rotation': 'Поворот вокруг X',
    'Y rotation': 'Поворот вокруг Y',
    'Z rotation': 'Поворот вокруг Z',
    'Playing. Stop to inspect another axis.': 'Идёт анимация. Останови её, чтобы выбрать другую ось.',
    'Stopped. The committed pose was restored.': 'Анимация остановлена. Сохранённое положение восстановлено.',
    'Create Assembly Context Point…': 'Создать точку контекста сборки…',
    'Create Assembly Context Point': 'Создать точку контекста сборки',
    'Refresh Assembly Context…': 'Обновить контекст сборки…',
    'Refresh Assembly Context': 'Обновить контекст сборки',
    'Choose the Exact Pinned Source for Assembly Context': 'Выберите закреплённую версию источника для контекста сборки',
    'Point in source coordinates: {point} {units}': 'Точка в координатах источника: {point} {units}',
    'Cached assembly reference point. Refresh it from the original assembly occurrence.':
        'Сохранённая опорная точка сборки. Обновляется через исходный экземпляр компонента.',
    'The assembly context point is already up to date.': 'Точка контекста сборки уже актуальна.',
    'Create a root construction point before inserting the external component.':
        'Создайте вспомогательную точку в корне сборки до вставки внешнего компонента.',
    'This source has a context for a different assembly occurrence.':
        'Этот файл уже связан с другим экземпляром компонента.',
    'This source already has a context point. Use Refresh Assembly Context.':
        'В файле уже есть точка контекста. Используйте «Обновить контекст сборки».',
    'This source does not contain an assembly context point.': 'В файле нет точки контекста сборки.',
    'The original assembly reference point is missing or unsupported.':
        'Исходная опорная точка сборки отсутствует или не поддерживается.',
    'Unsuppress the assembly context point in the source before refreshing it.':
        'Перед обновлением восстановите точку контекста в истории исходного файла.',
    'Saved the assembly context point and updated the pinned source revision.':
        'Точка контекста сохранена, версия источника в сборке обновлена.',
    'Edit External Component in Place': 'Редактировать внешний компонент в сборке',
    'Choose the Exact Pinned Source for Edit in Place': 'Выбрать сохранённую в сборке редакцию исходника',
    'Save changes to this source file: {path}': 'Изменения будут записаны в исходный файл: {path}',
    'Original: {size} {units}': 'Исходные размеры: {size} {units}',
    'Save Source and Update Assembly': 'Сохранить исходник и обновить сборку',
    'Assembly Undo restores the pinned revision, not the saved source file.': 'Ctrl+Z в сборке вернёт прежнюю редакцию ссылки, но не отменит запись исходного файла.',
    'Preview source volume: {volume} {units}³': 'Объём после изменения: {volume} {units}³',
    'Saved the source and updated this assembly reference.': 'Исходник сохранён, ссылка в этой сборке обновлена.',
    'The source was saved, but the assembly update did not finish. Review the assembly and use Update from File if it still shows the old revision.': 'Исходник сохранён, но обновление сборки не завершилось. Если в сборке осталась прежняя редакция, выбери «Обновить из файла».',
    'Close the source document tab before editing it in the assembly.': 'Перед редактированием в сборке закрой вкладку исходного документа.',
    'Show the external body in the assembly before editing it in place.': 'Сначала отобрази внешнее тело в сборке.',
    'The external body could not be isolated in the assembly view.': 'Не удалось выделить внешнее тело для предпросмотра в сборке.',
    'The pinned source must have exactly one reviewed assembly body.': 'В сохранённой редакции исходника должно быть ровно одно тело.',
    'Edit in Place requires a regular source without file aliases.': 'Для редактирования на месте нужен обычный исходный файл без жёстких ссылок.',
    'The selected source is read-only.': 'Исходный файл доступен только для чтения.',
    'The source changed while it was being read.': 'Файл изменился во время чтения.',
    'The source changed since preview. Nothing was written; reopen Edit in Place.': 'Файл изменился после предпросмотра. Ничего не записано. Открой редактирование ещё раз.',
    'Choose the exact pinned source revision or update the assembly first.': 'Выбери ту же редакцию исходника, которая сохранена в сборке, или сначала обнови сборку.',
    'Edit in Place requires the last active external step with no later Timeline steps.': 'Внешний компонент должен быть последним активным шагом в истории.',
    'Edit in Place currently requires one root Box, Cylinder or Sphere.': 'Пока поддерживается один корневой примитив: параллелепипед, цилиндр или сфера.',
    'Edit in Place currently requires one root Box, Cylinder or Sphere with literal dimensions.': 'Пока поддерживается один корневой параллелепипед, цилиндр или сфера с числовыми размерами.',
    'Enter finite source dimensions within the supported range.': 'Введи размеры в допустимом диапазоне.',
    'The dimension edit did not preserve the source body identity and material.': 'Не удалось сохранить идентификатор и материал исходного тела.',
    'The edited source could not preserve the other assembly bodies.': 'Не удалось сохранить остальные тела сборки без изменений.',
    'This source contains snapshot data not supported by Edit in Place.': 'В исходнике есть данные, которые редактирование на месте пока не поддерживает.',
    'Save the source without pending redo steps before editing it in place.': 'Перед редактированием на месте сохрани исходник без шагов, ожидающих повтора.',
    'The source contains unsupported snapshot attachments.': 'В исходнике есть неподдерживаемые вложения.',
    'The source has pending redo steps or its undo history is full.': 'В исходнике есть шаги, ожидающие повтора, или переполнена история отмены.',
    'The source snapshot does not contain one valid current solid.': 'В исходнике должно быть одно корректное твёрдое тело.',
    'The source geometry does not agree with its Timeline.': 'Геометрия исходника не совпадает с его историей.',
    'The staged source does not round-trip as the reviewed graph.': 'Подготовленный файл не восстановил проверенную историю операций.',
    'The staged source revision no longer matches the reviewed assembly update.': 'Подготовленная редакция больше не совпадает с проверенным обновлением сборки.',
    'Review External Replacement': 'Проверка замены компонента',
    'Choose a Replacement Source': 'Выбрать файл для замены',
    'Replace External Component…': 'Заменить внешний компонент…',
    '{count} unreadable or unrelated files were not included.': 'Не добавлено неподходящих или нечитаемых файлов: {count}.',
    'Only the files you selected are listed. No folder or online history is scanned.': 'Показаны только выбранные файлы. Поиск по папкам и онлайн-истории не выполняется.',
    ' · current': ' · текущая',
    'Solid volume': 'Объём тел',
    'Revision': 'Редакция',
    'Saved file': 'Сохранённый файл',
    'Use Revision': 'Применить редакцию',
    'Choose Saved External Revision': 'Выбор сохранённой редакции',
    'Choose Saved Revision…': 'Выбрать сохранённую редакцию…',
    'Solid volume: {old} → {new} {units}³': 'Объём тел: {old} → {new} {units}³',
    '{name}\nPinned revision: {old}\nSelected revision: {new}\nReviewed bodies: {count}': '{name}\nСохранённая редакция: {old}\nВыбранная редакция: {new}\nПроверенные тела: {count}',
    'Edit the external source design, then update its reference.': 'Измени внешний проект, затем обнови ссылку из файла.',
    'The selected revision is already pinned.': 'Эта редакция уже сохранена в сборке.',
    'Only this assembly reference will change. The source file will not be edited.': 'Изменится только ссылка в этой сборке. Файл источника не будет изменён.',
    'Apply Update': 'Применить обновление',
    'Root {axis} angle': 'Угол по оси {axis}',
    'Rotate about the source origin, then translate along the root axes.': 'Поворот вокруг начала координат источника, затем смещение по корневым осям.',
    'External source: {name} · pinned {revision}': 'Внешний источник: {name} · сохранённая редакция {revision}',
    'Review External Update': 'Проверка обновления ссылки',
    'Edit External Position': 'Изменить положение внешнего компонента',
    'Edit External Position…': 'Изменить положение внешнего компонента…',
    'Initial Position': 'Начальное положение',
    'Choose the External Source Revision': 'Выбрать файл источника',
    'Get Latest from File…': 'Обновить из файла…',
    'Open External Source': 'Открыть внешний источник',
    'Open External Source…': 'Открыть внешний источник…',
    'Insert External Component': 'Вставить внешний компонент',
    'Insert External Component…': 'Вставить внешний компонент…',
    'FluentCAD model (*.fcad)': 'Модель FluentCAD (*.fcad)',
    'Edit the original component earlier in the Timeline to update all linked instances.': 'Измени исходный компонент раньше в истории, чтобы обновить все связанные экземпляры.',
    'Root {axis} offset': 'Смещение по оси {axis}',
    'Enter a root XYZ offset from the original. The geometry stays linked.': 'Задай смещение по осям XYZ от оригинала. Геометрия останется связанной.',
    'Component copied. Paste to create another occurrence in this design.': 'Компонент скопирован. Вставь его, чтобы создать ещё один экземпляр в этом проекте.',
    'Paste': 'Вставить',
    'Edit Linked Position': 'Изменить положение экземпляра',
    'Edit Linked Position…': 'Изменить положение экземпляра…',
    'Paste Linked Component': 'Вставить связанный компонент',
    'Paste Linked Component…': 'Вставить связанный компонент…',
    'Paste New Component…': 'Вставить как новый компонент…',
    'Copy Component': 'Копировать компонент',
    'Delete would remove another body from the same or a later operation. Use Remove instead.': 'Затронуто другое тело из этой или более поздней операции. Выбери «Убрать».',
    'Delete requires independently created bodies at the end of the solid history. Use Remove to keep history.': 'Удалить можно только независимые тела в конце истории. Чтобы сохранить историю, выбери «Убрать».',
    'The model changed. Review Delete again.': 'Модель изменилась. Проверь удаление заново.',
    'Activate Root before deleting original operations.': 'Перед удалением исходных операций активируй корень.',
    'Delete the original Timeline operations.': 'Удалить исходные операции из истории.',
    'These original steps will be deleted. No Remove step will be added.': 'Эти исходные шаги будут удалены. Новый шаг «Убрать» не появится.',
    'Selected component': 'выбранный компонент',
    'Affected timeline steps': 'Затронутые шаги истории',
    'Delete “{name}”?': 'Удалить «{name}»?',
    'Delete from project': 'Удаление из проекта',
    'Delete…': 'Удалить…',
    'Create Components': 'Создать компоненты',
    'One component per root body. Geometry stays in place and existing Timeline operations are kept.':
        'Для каждого корневого тела создаётся свой компонент. Геометрия и история построения сохраняются.',
    'Component name': 'Имя компонента', 'Part Number': 'Обозначение',
    'Description': 'Описание', 'Component properties saved.': 'Свойства компонента сохранены.',
    'Body measurements are unavailable for this component.': 'Не удалось измерить тела этого компонента.',
    'Activate Root to edit component properties.': 'Активируйте корень, чтобы изменить свойства компонента.',
    'Created components without moving their bodies.': 'Компоненты созданы; тела остались на месте.',
    'Activate Root and select parametric solid bodies first.':
        'Активируйте корень и выберите тела параметрической модели.',
    'Enter a component name of at most 80 printable characters.':
        'Введите имя компонента длиной не более 80 символов.',
    'Base Feature': 'Базовая операция',
    'Create Base Feature': 'Создать базовую операцию',
    'Edit Base Feature': 'Редактировать базовую операцию',
    'Finish Base Feature': 'Завершить базовую операцию',
    'Bodies in Base Feature': 'Тела базовой операции',
    'Work on bodies in this Base Feature only. Finish adds one Timeline step.':
        'Изменяются только тела этой базовой операции. Завершение сохраняет один шаг в истории.',
    'Add Body': 'Добавить тело', 'Remove Body': 'Удалить тело',
    'Rename Body': 'Переименовать тело',
    'Apply Move / Copy': 'Переместить или скопировать',
    'Rotate around body center': 'Вращать вокруг центра тела',
    'Tool body': 'Тело-инструмент', 'Keep tool body': 'Оставить тело-инструмент',
    'Apply Combine': 'Применить булеву операцию',
    'Convert the current model to parametric history before creating a Base Feature.':
        'Перед созданием базовой операции переведите текущую модель в параметрический режим.',
    'The modeling context changed. Open the Base Feature again.':
        'Контекст моделирования изменился. Заново откройте базовую операцию.',
    'Model Parameters': 'Размеры операций', 'Model name': 'Имя размера',
    'Assign model name': 'Присвоить имя размера',
    'Use a model name such as d0 / 2 in supported later rows. Use name = expression for a separate document parameter.':
        'Используйте имя размера, например d0 / 2, в поддерживаемой последующей операции. '
        'Запись name = expression создаёт отдельный параметр документа.',
    'Add Text Parameter…': 'Добавить текстовый параметр…', 'Edit Text Parameter': 'Изменить текстовый параметр',
    'Literal text:': 'Текст:', 'Double-click to edit literal text.': 'Дважды щёлкните, чтобы изменить текст.',
    "3D Printing": "3D-печать",
    "Slicer": "Слайсер",
    "Choose or install…": "Выбрать или установить…",
    "Find official versions": "Найти официальные версии",
    "Install this version": "Установить эту версию",
    "Official downloads…": "Официальные загрузки…",
    "Locate installed slicer…": "Указать установленный слайсер…",
    "Find installed slicers": "Найти установленные слайсеры",
    "Selected installation": "Указанный вручную",
    "Found on this computer": "Найден на компьютере",
    "Looking for installed slicers…": "Поиск установленных слайсеров…",
    "Installed slicers found. Choose an application above.": "Слайсеры найдены. Выберите программу выше.",
    "No installed slicers found. Select the program file manually.": "Слайсеры не найдены. Укажите файл программы вручную.",
    "Select an executable application for this operating system.": "Укажите исполняемый файл программы для этой системы.",
    "Download this official version…": "Скачать эту официальную версию…",
    "Embed slicer window": "Встроить окно слайсера",
    "Embed the slicer window (experimental)": "Встроить окно слайсера (экспериментально)",
    "Detach slicer": "Отсоединить слайсер",
    "Waiting for the slicer window…": "Ожидание окна слайсера…",
    "Slicer embedded. Drop .fcad files in the FluentCAD area above it.": "Окно встроено. Перетаскивайте .fcad в область FluentCAD над ним.",
    "Could not embed this slicer window. It remains in a separate window.": "Не удалось встроить слайсер. Он открыт в отдельном окне.",
    "The slicer window was closed.": "Окно слайсера закрыто.",
    "Could not detach the slicer. Close its window or try again.": "Не удалось отсоединить слайсер. Закройте его окно или повторите попытку.",
    "Slicer is in a separate window.": "Слайсер открыт в отдельном окне.",
    "Could not identify one running slicer window. No second instance was started.":
        "Не удалось однозначно определить окно слайсера. Второй экземпляр не запущен.",
    "Use Show exported files to import the model manually.":
        "Откройте «Показать экспортированные файлы» и импортируйте модель вручную.",
    "STEP sent. If it did not appear here, check the separate slicer window or import the STEP manually.": "STEP передан. Если модели здесь нет, проверьте отдельное окно слайсера или импортируйте STEP вручную.",
    "Active slicer": "Активный слайсер",
    "Drop .fcad here": "Перетащите .fcad сюда",
    "Drop a project from your file manager here": "Перетащите сюда проект из файлового менеджера",
    "Project transfer options": "Действия с проектом",
    "3D Printing settings…": "Настройки 3D-печати…",
    "Install or locate this slicer in Preferences.": "Установите или укажите этот слайсер в настройках.",
    "The slicer opens in a separate window. Drop a .fcad project here to send it.": "Слайсер открывается в отдельном окне. Перетащите сюда проект .fcad, чтобы передать его.",
    "Starting the slicer…": "Запуск слайсера…",
    "STEP sent to the active slicer.": "STEP передан активному слайсеру.",
    "STEP sent. If it did not appear, use Show exported STEP to import it manually.": "STEP передан. Если модель не появилась, откройте экспортированный STEP вручную.",
    "Project queued. Locate a slicer in Preferences and it will be sent automatically.": "Проект в очереди. Укажите слайсер в настройках, и проект отправится автоматически.",
    "Release to send the project": "Отпустите, чтобы передать проект",
    "FluentCAD exports STEP and sends it to the selected slicer.": "FluentCAD создаст STEP и передаст его выбранному слайсеру.",
    "Install a slicer here, then switch between slicers in 3D Printing.": "Установите слайсер здесь. Переключение доступно на панели 3D-печати.",
    "Installed version": "Установленная версия",
    "Official version": "Официальная версия",
    "Slicer installation progress": "Ход установки слайсера",
    "Executable saved.": "Путь к программе сохранён.",
    "Looking up official releases…": "Поиск официальных версий…",
    "Connecting to the official download…": "Подключение к сайту загрузки…",
    "Downloading slicer…": "Загрузка слайсера…",
    "Verifying download…": "Проверка скачанного файла…",
    "Installing slicer…": "Установка слайсера…",
    "Select an official version.": "Выберите официальную версию.",
    "No matching versions. Use the vendor’s download page.": "Подходящих версий нет. Откройте страницу загрузок производителя.",
    "Slicer installed.": "Слайсер установлен.",
    "Remove version…": "Удалить версию…",
    "Remove slicer version": "Удалить версию слайсера",
    "Move {slicer} {version} to the system trash? Saved projects and exports are not removed.":
        "Переместить {slicer} {version} в корзину? Сохранённые проекты и экспортированные файлы не удаляются.",
    "Checking managed slicer files…": "Проверка файлов установленного слайсера…",
    "Only versions installed by FluentCAD with an installation record can be removed.":
        "Удалять можно только версии, для которых FluentCAD сохранил запись об установке.",
    "This slicer folder contains changed or extra files. Nothing was removed.":
        "В папке слайсера есть изменённые или новые файлы. Ничего не удалено.",
    "The slicer folder contains a link or unsafe entry. Nothing was removed.":
        "В папке слайсера есть ссылка или небезопасный объект. Ничего не удалено.",
    "Close this slicer version before removing it.": "Закройте эту версию слайсера перед удалением.",
    "Could not check whether the slicer is running.": "Не удалось проверить, запущен ли слайсер.",
    "The system trash could not accept this version. Nothing was permanently deleted.":
        "Не удалось переместить версию в корзину. Файлы не удалены безвозвратно.",
    "The slicer version was moved to the system trash.": "Версия слайсера перемещена в корзину.",
    "Wait for the slicer installation to finish.": "Дождитесь окончания установки слайсера.",
    "Copy STEP file paths": "Скопировать пути к STEP",
    "Send last STEP again": "Передать последний STEP ещё раз",
    "Retry failed projects": "Повторить экспорт",
    "Clear project queue": "Очистить очередь",
    "Open slicer again": "Снова открыть слайсер",
    "Could not export {file}: {error}": "Не удалось экспортировать {file}: {error}",
    "STEP paths copied.": "Пути к STEP скопированы.",
    "Project queue cleared.": "Очередь проектов очищена.",
    "The slicer is starting. STEP will be sent when it is ready.": "Слайсер запускается. STEP будет отправлен, когда окно откроется.",
    "Waiting for slicers to close. Answer any save prompts in the slicer.": "Ожидание закрытия слайсеров. Ответьте на запросы о сохранении в слайсере.",
    "Keep FluentCAD open": "Не закрывать FluentCAD",
    "A slicer is still open. Close it in its own window, or keep FluentCAD open.": "Слайсер ещё открыт. Закройте его окно или оставьте FluentCAD открытым.",
    "Close the slicer before closing FluentCAD.": "Закройте слайсер перед выходом из FluentCAD.",
    "Cancel download": "Отменить загрузку",
    "Cancelling slicer installation…": "Отмена установки слайсера…",
    "Slicer installation cancelled.": "Установка слайсера отменена.",
    "Could not open the slicer. You can import the exported STEP manually.": "Не удалось открыть слайсер. Готовый STEP можно импортировать вручную.",
    "Open installation folder": "Открыть папку установки",
    "Show exported files": "Показать файлы экспорта",
    "Copy exported file paths": "Скопировать пути к файлам экспорта",
    "Send last export again": "Передать последний экспорт ещё раз",
    "The slicer is starting. The model will be sent when it is ready.": "Слайсер запускается. Модель будет отправлена, когда окно откроется.",
    "Model sent to the active slicer.": "Модель передана активному слайсеру.",
    "Could not open the slicer. You can import the exported model manually.": "Не удалось открыть слайсер. Готовую модель можно импортировать вручную.",
    "Model sent. If it did not appear, use Show exported files to import it manually.": "Модель передана. Если она не появилась, откройте файлы экспорта и импортируйте вручную.",
    "Preparing the model from the saved project…": "Подготовка модели из сохранённого проекта…",
    "Preparing a color 3MF and a precise STEP…": "Подготовка цветного 3MF и точного STEP…",
    "Exported file paths copied.": "Пути к файлам экспорта скопированы.",
    "Transfer format": "Формат передачи",
    "Transfer model": "Передача модели",
    "Drop the project into either card": "Отпустите проект в одной из карточек",
    "Without colors": "Без цвета",
    "With colors": "С цветом",
    "Ask each time": "Спрашивать каждый раз",
    "Without colors (STEP)": "Без цвета (STEP)",
    "With colors (3MF)": "С цветом (3MF)",
    "How should FluentCAD send the model to the slicer?": "Как передать модель в слайсер?",
    "Change the default in Preferences → 3D Printing.": "Режим по умолчанию можно изменить в настройках 3D Printing.",
    "Send model": "Передать модель",
    "Do not show this window again": "Больше не показывать это окно",
    "Open the transfer format setting.": "Открыть настройку формата передачи.",
    "Automatic formats do not open the transfer dialog.": "При выборе постоянного формата окно не открывается.",
    "Slicer installation": "Установка слайсера",
    "No failed project files were found.": "Не найдены файлы для повторного экспорта.",
    "Export geometry only without color conversion.": "Передать только геометрию, без обработки цветов.",
    "Preserve appearance colors when the slicer supports them.": "Сохранить цвета моделей, если слайсер их поддерживает.",
    "Install or locate a slicer": "Установить или найти слайсер",
    "Send current model": "Передать текущую модель",
    "Choose .fcad…": "Выбрать .fcad…",
    "Open slicer": "Открыть слайсер",
    "Show exported STEP": "Показать экспортированный STEP",
    "Send queued project": "Передать проект из очереди",
    "Send to 3D Printing": "Передать в 3D-печать",
    "No writable installation folder. Locate an existing installation.": "Нет доступной папки установки. Укажите установленный слайсер.",
    "Choose a project or send the current committed model.": "Выберите проект или передайте текущую модель.",
    "Queued files: {count}.": "Файлов в очереди: {count}.",
    "Started the slicer in a separate window.": "Слайсер запущен в отдельном окне.",
    "Sent the STEP to the slicer. If it did not appear, import the exported STEP manually.": "STEP передан слайсеру. Если модель не появилась, откройте экспортированный STEP вручную.",
    "The slicer opens in its own window. Printing never starts automatically.": "Слайсер открывается в отдельном окне. Печать не запускается автоматически.",
    "Drop a .fcad project here from Explorer or Local Projects.\nFluentCAD creates a separate STEP and opens it in the chosen slicer.": "Перетащите проект .fcad из Проводника или Локальных проектов.\nFluentCAD создаст отдельный STEP и передаст его выбранному слайсеру.",
    'OK': 'ОК', 'Cancel': 'Отмена', 'Apply': 'Применить', 'Save': 'Сохранить', 'Discard': 'Отбросить',
}


class ShellLanguage(QtCore.QObject):
    changed = QtCore.Signal()

    def __init__(self, owner):
        super().__init__(owner.window)
        self.owner = owner
        self.locale = 'English'
        self.tooltips = True
        QtWidgets.QApplication.instance().installEventFilter(self)

    def configure(self, locale, tooltips):
        language_changed = self.locale != locale
        self.locale = locale
        self.tooltips = tooltips
        if not tooltips:
            QtWidgets.QToolTip.hideText()
        self.translate_tree(self.owner.window)
        tabs = self.owner.tool_tabs
        titles = getattr(self.owner, '_design_tab_titles', {'solid': 'Solid', 'sketch': 'Sketch'})
        for key, title in titles.items():
            index = tabs.indexOf(self.owner.tool_tabs_widgets[key])
            if index >= 0:
                tabs.setTabText(index, self.text(title).upper())
        for tab in self.owner.tool_tabs_widgets.values():
            for group in tab.findChildren(RibbonGroup):
                group.set_language(self.text, self.locale)
            if overflow := getattr(tab, 'ribbon_overflow', None):
                overflow.set_language(self.text)
        if language_changed:
            if refresh_browser := getattr(getattr(self.owner, 'model_browser', None), 'set_language', None):
                refresh_browser(self.text)
            self.changed.emit()

    def text(self, original):
        return _RU.get(original, original) if self.locale == 'Russian' else original

    def translate_tree(self, widget):
        for control in [widget, *widget.findChildren(QtCore.QObject)]:
            self.translate(control)

    def translate(self, control):
        if isinstance(control, (QtWidgets.QAbstractButton, QtWidgets.QLabel, QtGui.QAction)):
            self.apply_text(control, 'text', 'setText')
        elif isinstance(control, QtWidgets.QDialog):
            self.apply_text(control, 'windowTitle', 'setWindowTitle')
        elif isinstance(control, QtWidgets.QLineEdit):
            self.apply_text(control, 'placeholderText', 'setPlaceholderText')

    def apply_text(self, control, getter, setter):
        actual = getattr(control, getter)()
        saved = control.property('shellOriginal')
        original = saved if saved is not None and actual == control.property('shellDisplay') else actual
        translated = self.text(original)
        if translated != actual:
            control.setProperty('shellOriginal', original)
            control.setProperty('shellDisplay', translated)
            getattr(control, setter)(translated)

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind not in (QtCore.QEvent.ToolTip, QtCore.QEvent.Show) or not isinstance(watched, QtWidgets.QWidget):
            return False
        if not isValid(self.owner.window) or not isValid(watched):
            return False
        host = self.owner.window
        if watched.window() is not host and not host.isAncestorOf(watched):
            # A nested ribbon popup is a separate Qt window. Its group still
            # identifies the owner even when Qt's widget ancestry stops there.
            group = getattr(watched, 'group', None) if isinstance(watched, RibbonCommandMenu) else None
            if group is None or not isValid(group) or group.window() is not host:
                return False
        if kind == QtCore.QEvent.ToolTip and not self.tooltips:
            return True
        if kind == QtCore.QEvent.Show and isinstance(watched, (QtWidgets.QMenu, QtWidgets.QDialog)):
            self.translate_tree(watched)
        return False

"""Translate shared controls, menus and toolbar captions."""
from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import isValid


_RU = {
    'File': 'Файл', 'Design': 'Модель', 'Solid': 'Тела', 'Sketch': 'Эскиз', 'Create': 'Создание',
    'DESIGN': 'МОДЕЛЬ', 'Pin to Toolbar': 'Закрепить на панели',
    'Modify': 'Изменение', 'Construct': 'Построения', 'Inspect': 'Проверка', 'Select': 'Выделение',
    'View': 'Вид', 'Timeline': 'История', 'More': 'Ещё', 'All commands': 'Все команды',
    'Local Projects': 'Локальные проекты', 'Recent Projects': 'Недавние проекты',
    'Find a local project': 'Поиск локального проекта', 'No recent projects': 'Нет недавних проектов',
    'No matching projects': 'Ничего не найдено', 'Pin project': 'Закрепить проект',
    'Unpin project': 'Открепить проект', 'Remove from recent projects': 'Убрать из недавних',
    'Browser': 'Дерево проекта', 'Project browser': 'Дерево проекта', 'Find in project': 'Поиск в проекте', 'New Project': 'Новый проект',
    'Open Project…': 'Открыть проект…', 'Save model': 'Сохранить', 'Save model as…': 'Сохранить как…',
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
    'Fillet': 'Скругление', 'Chamfer': 'Фаска', 'Hole': 'Отверстие', 'Thread': 'Резьба', 'Shell': 'Оболочка',
    'Draft': 'Уклон', 'Combine': 'Объединить', 'Press Pull': 'Нажать / вытянуть', 'Offset Face': 'Смещение грани',
    'Trim': 'Обрезать', 'Extend': 'Удлинить', 'Offset': 'Смещение', 'Mirror': 'Отразить',
    'One body': 'Одно тело', 'All bodies': 'Все тела', 'Create Copy': 'Создать копию',
    'Move / Copy': 'Переместить / копировать', 'Scale': 'Масштаб', 'Dimension': 'Размер',
    'Sketch Dimension': 'Размер эскиза', 'Split Face': 'Разделить грань', 'Split Body': 'Разделить тело',
    'Zoom to fit': 'Вписать модель', 'Undo': 'Отменить действие', 'Redo': 'Повторить действие',
    'Rename body': 'Переименовать тело', 'Delete body…': 'Удалить тело…', 'Select body': 'Выбрать тело',
    'Select Other': 'Выбрать другой объект', 'Clear selection': 'Снять выделение',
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
    'Options': 'Параметры', 'Linetype': 'Тип линии', 'Look At': 'Взгляд на плоскость',
    'Sketch Grid': 'Сетка эскиза', 'Snap': 'Привязка', 'Slice': 'Сечение',
    'Show Profile': 'Показать профили', 'Show Points': 'Показать точки',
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
    'Draft Analysis': 'Анализ уклонов', 'Zebra Analysis': 'Анализ «Зебра»',
    'New Draft Analysis…': 'Создать анализ уклонов…', 'New Zebra Analysis…': 'Создать анализ «Зебра»…',
    'Select a straight edge, an axis, or a planar face.': 'Выберите прямое ребро, ось или плоскую грань.',
    'High Quality': 'Высокое качество', 'Lock Stripes': 'Зафиксировать полосы',
    'Repeats': 'Количество полос', 'Vertical': 'По вертикали', 'Horizontal': 'По горизонтали',
    'Saved direction': 'Сохранённое направление', 'Flip Direction': 'Развернуть направление',
    'Negative Limit': 'Отрицательный предел', 'Positive Limit': 'Положительный предел', 'Tolerance Zone ±': 'Зона допуска ±',
    'Negative draft     Zero     Positive draft': 'Отрицательный      Ноль      Положительный',
    'Rename Analysis': 'Переименовать анализ', 'Construction axis': 'Вспомогательная ось',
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
    'Secondary Units': 'Дополнительные единицы', 'XYZ Delta': 'Смещение XYZ',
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
    'Remove Saved Color': 'Удалить сохранённый цвет', 'Choose…': 'Выбрать…',
    'Also update bodies using the previous color': 'Также перекрасить тела с прежним цветом',
    'Opacity Control': 'Непрозрачность', 'Custom Opacity': 'Своя непрозрачность',
    'Custom Opacity…': 'Своя непрозрачность…', 'Opacity (%)': 'Непрозрачность (%)',
    'Select bodies in the canvas or Browser. Ctrl-click to add or remove a body, or drag a swatch onto a body.':
        'Выберите тела на холсте или в дереве. Ctrl+щелчок меняет выделение. Цвет можно перетащить на тело.',
    'Change Parameters': 'Параметры модели', 'Add parameter': 'Добавить параметр', 'Remove selected': 'Удалить выбранное',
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
    "Plain STEP": "Обычный STEP",
    "Color 3MF": "Цветной 3MF",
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
    def __init__(self, owner):
        super().__init__(owner.window)
        self.owner = owner
        self.locale = 'English'
        self.tooltips = True
        QtWidgets.QApplication.instance().installEventFilter(self)

    def configure(self, locale, tooltips):
        self.locale = locale
        self.tooltips = tooltips
        self.translate_tree(self.owner.window)
        tabs = self.owner.tool_tabs
        for key, title in (('solid', 'Solid'), ('sketch', 'Sketch')):
            tabs.setTabText(tabs.indexOf(self.owner.tool_tabs_widgets[key]), self.text(title).upper())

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
        if watched.window() is not self.owner.window and not self.owner.window.isAncestorOf(watched):
            return False
        if kind == QtCore.QEvent.ToolTip and not self.tooltips:
            return True
        if kind == QtCore.QEvent.Show and isinstance(watched, (QtWidgets.QMenu, QtWidgets.QDialog)):
            self.translate_tree(watched)
        return False

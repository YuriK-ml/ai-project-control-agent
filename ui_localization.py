"""Streamlit presentation translations. Source data and saved content are never translated."""

import streamlit as st
from streamlit.runtime.scriptrunner import get_script_run_ctx


EN = {
    "Удалить": "Delete",
    "Удалить задание „{name}“? Сохранённые отчёты останутся в архиве": 'Delete job “{name}”? Saved reports will remain in the archive',
    "Задание изменено. Перед запуском сохраните изменения": "The job has changed. Save changes before running it",
    "Создание и сохранение заданий, ручной или автоматический запуск анализа графиков проектов. Формирование управленческих отчётов и рекомендаций.": "Create and save analysis jobs, run project schedule analysis manually or automatically, and generate management reports and recommendations.",
    "Просмотр сохранённых отчётов и графиков проектов, контрольных отклонений и нормативной базы RAG.": "Review saved reports, project schedules, control deviations, and the RAG knowledge base.",
    "Поиск управленческих проблем в архивных отчётах и положений нормативных документов. AI-консультации по выбранным материалам.": "Search management issues in archived reports and regulatory provisions. AI consultations based on selected materials.",
    "Материал {number}: {size} символов, максимум {limit}. Исключите его из выбора; автоматическая обрезка не выполняется.":
        "Material {number}: {size} characters, maximum {limit}. Deselect it; automatic truncation is not performed.",
    "Выбрано материалов: {count} из {limit}; объём с метаданными: {size} из {total} символов. Снимите часть отметок.":
        "Selected materials: {count} of {limit}; size including metadata: {size} of {total} characters. Deselect some materials.",
    "История нормативного поиска": "Regulatory search history",
    "Фрагментов: {count}": "Excerpts: {count}",
    "Версия {version}": "Version {version}",
    "Первая версия для пилотной эксплуатации": "First release for pilot operation",
    "Руководство пользователя": "User Guide", "История": "History", "Поисковые запросы": "Search queries",
    "AI-консультации": "AI consultations", "Открыть": "Open", "Сохранённая консультация": "Saved consultation",
    "История доступна только текущему Basic Auth-логину. При общих реквизитах она общая для использующих их людей.":
        "History belongs to the current Basic Auth login. People sharing credentials share this history.",
    "Некоторые записи истории повреждены. Доступные записи показаны; исходный файл не перезаписывается.":
        "Some history records are damaged. Valid records are shown; the original file is not overwritten.",
    "Поиск выполнен, но историю сохранить не удалось. Проверьте доступность хранилища.":
        "Search completed, but history could not be saved. Check storage availability.",
    "Ответ получен, но историю сохранить не удалось. Скопируйте ответ и проверьте хранилище.":
        "The answer is ready, but history could not be saved. Copy the answer and check storage.",
    "Project Intelligence": "Project Intelligence", "Поисковый запрос": "Search query",
    "Вопрос к AI": "Question for AI",
    "Гибридный поиск по нормативной базе": "Hybrid regulatory search",
    "Ищет по смыслу и ключевым словам. Результаты объединяются в один список. Отключите для обычного семантического поиска":
        "Searches by meaning and keywords, combining results into one list. Turn off for standard semantic search",
    "AI ответит на этот вопрос, используя только отмеченные вами материалы. Перед отправкой вопрос можно изменить":
        "AI will answer this question using only the materials you selected. You can edit the question before submitting it",
    "Предложить вопрос по выбранным материалам": "Suggest a question from selected materials",
    "Предложенный вопрос": "Suggested question",
    "Заменить вопрос предложенным": "Replace with suggested question",
    "Закрыть просмотр": "Close preview",
    "Тема и цель: {query}": "Topic and objective: {query}",
    "Сопоставь только отмеченные управленческие проблемы из архивных отчётов с отмеченными нормативными требованиями. Отделяй подтверждённые сведения от предположений и предложи обоснованные действия.":
        "Compare only the selected management issues from archived reports with the selected regulatory requirements. Distinguish supported information from assumptions and suggest justified actions.",
    "Объясни требования только отмеченных нормативных материалов применительно к теме вопроса и укажи предусмотренные ими действия.":
        "Explain the requirements in only the selected regulatory materials as they relate to the question, and identify the actions they prescribe.",
    "Проанализируй только отмеченные управленческие проблемы из архивных отчётов, сопоставь изложенные факты и оценки и предложи обоснованные действия. Не считай архивные AI-оценки независимо подтверждёнными фактами.":
        "Analyze only the selected management issues from archived reports, compare the stated facts and assessments, and suggest justified actions. Do not treat archived AI assessments as independently verified facts.",
    "Не придумывай факты, причины задержек или отсутствующие документы. Если выбранных материалов недостаточно, явно укажи ограничения.":
        "Do not invent facts, causes of delays, or missing documents. If the selected materials are insufficient, state the limitations explicitly.",
    "Предложенный вопрос: {size} символов, максимум {limit}. Сократите поисковый запрос или задайте вопрос вручную.":
        "Suggested question: {size} characters, maximum {limit}. Shorten the search query or enter a question manually.",
    "Нормативный пункт: {clause}": "Provision: {clause}",
    "№ {number} — {source}": "No. {number} — {source}",
    "Пункт {clause}": "Provision {clause}",
    "Индекс несовместим с текущим форматом. Перестройте индекс по проверенным TXT.": "Index incompatible with the current format. Rebuild it from reviewed TXT files.",
    "Индексация не выполнена. Проверьте TXT, зависимости и доступ к OpenAI.": "Indexing failed. Check the TXT files, dependencies and OpenAI access.",
    "В разработке": "Under development", "Анализ от {date}": "Analysis dated {date}",
    "ID отчёта: {id}": "Report ID: {id}", "Использованные источники": "Sources used",
    "История консультаций": "Consultation history",
    "Поиск и AI-консультации": "Search and AI consultations",
    "Раздел в разработке. Доступны поиск по источникам и экспериментальные AI-консультации":
        "Section under development. Source search and experimental AI consultations are available",
    "Будущий функционал. Портфельная аналитика находится в разработке":
        "Future functionality. Portfolio analytics is under development",
    "Все источники": "All sources", "Корпоративные нормативные документы": "Corporate regulatory documents",
    "Архив отчётов по проектам": "Project report archive",
    "Число нормативных фрагментов": "Number of regulatory excerpts",
    "Включить в AI-контекст": "Include in AI context", "Сортировка": "Sort order",
    "По дате анализа, новые сначала": "Analysis date, newest first", "По релевантности": "Relevance",
    "Найдено проблем: {count}. Страниц: {pages}.": "Issues found: {count}. Pages: {pages}.",
    "Страница": "Page", "Открыть сохранённый отчёт": "Open saved report",
    "Факты": "Facts", "Управленческая оценка": "Management assessment",
    "Выбрано материалов: {count}": "Selected materials: {count}",
    "Сформировать AI-ответ": "Generate AI answer",
    "Найти в источниках": "Search sources", "Найденные фрагменты": "Retrieved excerpts",
    "Ищу информацию…": "Searching for information…",
    "Поиск по документам может использовать платный embeddings API; до 10 попыток за сеанс. Лимит AI-консультаций относится только к генеративным ответам.":
        "Document search may use a paid embeddings API; up to 10 attempts per session. The AI consultation limit counts generative answers only.",
    "В режиме просмотра доступен поиск только в архиве отчётов.": "Read-only users can search the report archive only.",
    "Ищу информацию и формирую ответ…": "Searching for information and preparing an answer…",
    "Формирую портфельное заключение…": "Preparing the portfolio overview…",
    "Найти в отчётах": "Search reports",
    "Совпадения из архива отчётов": "Matches from the report archive",
    "Источники информации": "Information sources",
    "Корпоративные документы и отчёты": "Corporate documents and reports",
    "Ваш вопрос": "Your question", "Поиск по архиву": "Search archive",
    "Получить AI-ответ": "Get AI answer",
    "Ответы формируются на основе корпоративных документов и сохранённых отчётов с указанием источников":
        "Answers are based on corporate documents and saved reports, with source references",
    "Недавние вопросы": "Recent questions", "Выберите вопрос": "Select a question",
    "AI-консультации: использовано {used} из 10": "AI consultations: {used} of 10 used",
    "Лимит текущего сеанса, независим от запусков Project Agent":
        "Current session limit, independent of Project Agent runs",
    "Не удалось выполнить консультацию. Этап: {stage}. Код: {code}.":
        "Consultation failed. Stage: {stage}. Code: {code}.",
    "Доступ и лимит": "Access and limit", "Нормативный поиск": "Regulatory search",
    "Подключение к AI": "AI configuration", "Подготовка контекста": "Context preparation",
    "Запрос к AI": "AI request", "Ответ AI": "AI response", "Проверка ответа AI": "AI response validation",
    "Ассистент знаний": "Knowledge Assistant", "Портфельная аналитика": "Portfolio Analytics",
    "Исторические AI-оценки не являются независимо подтверждёнными фактами. Сводка не заменяет управление портфелем.":
        "Historical AI assessments are not independently verified facts. A summary does not replace portfolio management.",
    "Архив недоступен.": "Archive unavailable.",
    "Повреждённых записей пропущено: {count}": "Invalid records skipped: {count}",
    "Область поиска": "Search scope", "Оба источника": "Both sources",
    "Нормативные документы": "Regulatory documents", "Архив отчётов": "Report archive",
    "Локальный поиск бесплатен. Ответ: один LLM-вызов; до 10 запросов за сеанс, до 3 нормативных фрагментов и 5 архивных совпадений.":
        "Local search is free. Answers use one LLM call; up to 10 requests per session, 3 regulatory excerpts and 5 archive matches.",
    "Вопрос": "Question", "Найти в архиве": "Search archive",
    "Подтверждающие сведения не найдены.": "No supporting evidence found.",
    "Получить ответ с источниками": "Answer with sources",
    "Консультация недоступна: проверьте доступ, лимит сеанса, источники и подключение к API.":
        "Consultation unavailable: check permissions, session limit, sources and API connectivity.",
    "Успешных архивных анализов пока нет.": "No successful archived analyses yet.",
    "Проекты для сводки": "Projects to summarize", "С даты анализа": "Analysis date from",
    "По дату анализа": "Analysis date to", "Начало периода должно быть не позже окончания.": "Start date must not follow end date.",
    "Проектов: {projects}; запусков: {runs}; упоминаний проблем: {issues}; различных точных формулировок: {distinct}.":
        "Projects: {projects}; runs: {runs}; issue occurrences: {issues}; distinct exact formulations: {distinct}.",
    "Повторы — одинаковые формулировки и ссылки в разных отчётах, не уникальные непрерывные инциденты. Изменение числа AI-замечаний не доказывает изменение состояния проектов.":
        "Repetitions are identical wording and references across reports, not unique continuous incidents. Changes in AI issue counts do not prove project state changes.",
    "Проблема": "Issue", "Рекомендация": "Recommendation", "Отчёт": "Report", "Дата анализа": "Analysis date",
    "Повторяющиеся формулировки": "Repeated formulations",
    "Архивных AI-оценок недостаточно для вывода о фактической динамике сроков, прогресса или устранении рисков.":
        "Archived AI assessments cannot establish factual changes in dates, progress or risk resolution.",
    "Сводное заключение использует ограниченную выборку; полный состав показан в таблице. До 10 платных запросов за сеанс совместно с ассистентом.":
        "The conclusion uses a bounded sample; the full selection is shown in the table. Up to 10 paid requests per session shared with the assistant.",
    "Сформировать сводное заключение": "Generate management overview", "Оценка проекта": "Project assessment",
    "Источников в контексте заключения: {count}": "Sources in the overview context: {count}",
    "Доступ запрещён: имя авторизованного пользователя не подтверждено сервером.":
        "Access denied: the server has not confirmed an authenticated user.",
    "Режим просмотра — изменение данных недоступно": "Read-only mode — changes are unavailable",
    "Сохранённых заданий пока нет.": "No saved control jobs yet.",
    "Сохранённый индекс: {availability}": "Saved index: {availability}",
    "найден": "found", "не найден": "not found",
    "Поиск и обновление базы знаний недоступны в режиме просмотра. Сохранённые нормативные выводы доступны в отчётах.":
        "Knowledge base search and updates are unavailable in read-only mode. Saved regulatory findings remain available in reports.",
    "Сгенерировать письма заново": "Regenerate letters",
    "Подтвердить повторную генерацию": "Confirm regeneration",
    "Отмена": "Cancel",
    "Предыдущие черновики и сохранённые решения будут удалены. Новые письма не будут отправлены автоматически.":
        "Previous drafts and saved decisions will be deleted. New letters will not be sent automatically.",
    "Повторная генерация недоступна: проверьте сохранённое состояние отправки.":
        "Regeneration is unavailable: check the saved sending status.",
    "Повторная генерация не выполнена. Прежние письма и решения сохранены.":
        "Regeneration failed. Previous letters and decisions have been preserved.",
    "Управление отчётами": "Manage reports", "Выбрать все": "Select all", "Снять выделение": "Clear selection",
    "Удалить выбранные ({count})": "Delete selected ({count})",
    "Отчётов к удалению: {count}. Отчёты, письма и решения будут удалены окончательно.":
        "Reports to delete: {count}. Reports, letters and decisions will be permanently deleted.",
    "Подтвердить удаление": "Confirm deletion",
    "Не удалось удалить отчёты. Обновите список и проверьте доступность файлов и состояние отправки.":
        "Could not delete reports. Refresh the list and check file availability and sending status.",
    "Архивный анализ": "Archived analysis",
    "Использовано {used} из {limit} запусков. Осталось {remaining}": "Used {used} of {limit} runs. Remaining: {remaining}",
    "Суточный лимит исчерпан. Задания приостановлены; после смены суток включите их вручную.":
        "Daily limit reached. Jobs are paused; enable them manually after the day changes.",
    "Язык отчёта": "Report language", "Язык отчёта: ": "Report language: ",
    "Принято сервером": "Accepted by server", "Результат неизвестен": "Outcome unknown",
    "Агент": "Agent", "Дополнительно": "Additional", "Раздел": "Section",
    "Интеллектуальный контроль исполнения проектов": "Intelligent project execution control",
    "Отчёты": "Reports", "Графики проектов": "Project schedules", "База знаний (RAG)": "Knowledge base (RAG)",
    "Настройка и запуск агента": "Configure and run the agent", "Задание контроля": "Control job",
    "Новое задание": "New job", "**Параметры задания**": "**Job parameters**",
    "Название задания": "Job name", "Периодичность контроля": "Control interval", "Графики": "Schedules",
    "Задача для анализа (необязательно)": "Analysis request (optional)",
    "Каждый час": "Every hour", "Каждые 3 часа": "Every 3 hours",
    "Каждые 12 часов": "Every 12 hours", "Каждые 24 часа": "Every 24 hours",
    "Включено": "Enabled", "Выключено": "Disabled", "Включён": "Enabled", "Выключен": "Disabled",
    "Приостановлен": "Paused", "Создать задание": "Create job", "Сохранить задание": "Save job",
    "Запустить сейчас": "Run now", "Удалить задание": "Delete job", "Открыть отчёт задания": "Open job report",
    "После сохранения включает контроль по расписанию. Снимите флажок и сохраните, чтобы приостановить.":
        "Enables scheduled control when saved. Clear the checkbox and save to pause.",
    "Для контроля по расписанию включите задание и сохраните. Запуск сейчас использует сохранённые параметры и сегодняшнюю дату.":
        "Enable and save the job for scheduled control. Run now uses saved parameters and today's date.",
    "Сохраняет выбранные графики, периодичность, задачу и состояние контроля. Анализ не запускается.":
        "Saves schedules, interval, analysis request and enabled state. Does not start analysis.",
    "Однократно запускает агента с сохранёнными параметрами, даже для приостановленного задания. Изменения сначала сохраните.":
        "Runs the agent once using saved parameters, even for a paused job. Save changes first.",
    "Удаляет задание и его расписание. Сохранённые отчёты и письма остаются.":
        "Deletes the job and its schedule. Saved reports and letters are retained.",
    "Не удалось прочитать задания. Обратитесь к администратору.": "Could not read jobs. Contact the administrator.",
    "Найдены прежние настройки. Они не запускаются автоматически. Проверьте их и создайте задание.":
        "Legacy settings found. They will not run automatically. Review them and create a job.",
    "Некоторые сохранённые графики недоступны. Проверьте выбор.": "Some saved schedules are unavailable. Review the selection.",
    "Не удалось сохранить задание. Проверьте поля или повторите после завершения проверки.":
        "Could not save the job. Check the fields or retry after the current check finishes.",
    "Повторное нажатие пропущено. Дождитесь 5 секунд.": "Repeated click ignored. Wait 5 seconds.",
    "Агент проверяет проекты...": "The agent is checking projects...",
    "Проверка недоступна: другая проверка уже выполняется или данные недоступны.":
        "Check unavailable: another check is running or the data is unavailable.",
    "Не удалось удалить задание. Возможно, агент сейчас выполняет анализ.": "Could not delete the job. The agent may be running an analysis.",
    "Ещё не запускалось": "Not run yet", "Выполняется": "Running", "Успешно": "Successful",
    "Ошибка": "Failed", "Не завершено": "Incomplete", "Прервано": "Interrupted",
    "Контроль: ": "Control: ", "Последний запуск: ": "Last run: ", "Следующий запуск: ": "Next run: ",
    "Результат: ": "Result: ",
    "Проверка не завершена успешно. Подробности доступны в отчёте, если он сохранён.":
        "The check did not complete successfully. See the report for details, if saved.",
    "Данные последней загруженной выгрузки могут отличаться от данных сохранённого отчёта":
        "The latest imported data may differ from the data in a saved report",
    "Проект": "Project", "Нет доступных графиков.": "No schedules available.",
    "Не удалось прочитать список графиков Project Server.": "Could not read the Project Server schedule list.",
    "Не удалось открыть график. Проверьте загруженную выгрузку.": "Could not open the schedule. Check the imported export.",
    "Уровень": "Level", "Наименование": "Name", "Начало": "Start", "Окончание": "Finish",
    "Прогресс, %": "Progress, %", "Статус": "Status", "Внешняя работа": "External task",
    "Не начато": "Not started", "В работе": "In progress", "Завершено": "Completed",
    "Элементов графика": "Schedule items", "Найдено контрольных отклонений": "Control deviations found",
    "Контрольные проверки": "Control checks", "Контрольные отклонения не выявлены.": "No control deviations found.",
    "График": "Schedule", "Код": "Code", "Название": "Name", "Окончание (UTC)": "Finish (UTC)",
    "Правило": "Rule", "Дней просрочки": "Days overdue",
    "Управленческий отчёт": "Management report", "Общие управленческие действия": "Overall management actions",
    "Требует внимания": "Attention required", "Значимых проблем не выявлено": "No significant issues found",
    "Недостаточно данных": "Insufficient data", "Высокий": "High", "Средний": "Medium", "Низкий": "Low",
    " · Оценка: ": " · Assessed: ", "Приоритет: ": "Priority: ", "без кода": "no code", "Работы ": "Tasks ",
    "Подтверждённые факты": "Confirmed facts", "Управленческая оценка": "Management assessment",
    "Обоснование приоритета": "Priority rationale", "Неопределённость": "Uncertainty",
    "Рекомендуемое действие": "Recommended action", " — пункт ": " — clause ",
    "Запуск: ": "Run: ", "Дата анализа: ": "Analysis date: ", "Выполнение: ": "Execution: ",
    "Режим: ": "Mode: ", "Ручной": "Manual", "Агентный": "Agent", "Графики: ": "Schedules: ",
    "Задача анализа не сохранена.": "Analysis request was not saved.", "Задача анализа: ": "Analysis request: ",
    "Стандартный анализ": "Standard analysis", "Автоматический выбор агента": "Agent's automatic choice",
    "Режим RAG: ": "RAG mode: ", "Не сохранён": "Not saved", "не сохранён": "not saved",
    "Фактических обращений к RAG: {count}": "Actual RAG calls: {count}",
    "Анализ не завершён успешно. Управленческий результат отсутствует.":
        "Analysis did not complete successfully. No management result is available.",
    "Не удалось открыть файл архива: ": "Could not open archive file: ",
    "Сохранённых анализов пока нет.": "No saved analyses yet.", "Отчёт": "Report",
    "Письма по проектам": "Project letters", "Черновики для проверки, копирования и ручной отправки.":
        "Drafts for review, copying and manual sending.", "Подготовить письма": "Prepare letters",
    "Не удалось прочитать сохранённые письма. Файл писем и исходный анализ не изменены.":
        "Could not read saved letters. The letters file and original analysis are unchanged.",
    "Подготавливаются черновики писем...": "Preparing draft letters...",
    "Не удалось подготовить письма. Результаты анализа сохранены. Повторите попытку.":
        "Could not prepare letters. Analysis results are saved. Please try again.",
    "Подготовлены: ": "Prepared: ", "Справочник адресатов": "Recipient directory", "ФИО": "Full name",
    "Запись справочника": "Directory entry", "Новый адресат": "New recipient", "Сохранить адресата": "Save recipient",
    "Не удалось сохранить адресата. Проверьте ФИО, один email и доступность файла справочника.":
        "Could not save the recipient. Check the name, a single email address and directory file access.",
    "Отправка недоступна. ": "Sending unavailable. ", " Просмотр и сохранение решений доступны.":
        " Viewing and saving decisions remain available.",
    "Черновик": "Draft", "Отложено": "Deferred", "Отклонено": "Rejected",
    "Отправка начата; результат требует ручной проверки": "Sending started; the result requires manual verification",
    "SMTP-сервер принял письмо; доставка получателю не подтверждена":
        "SMTP server accepted the letter; delivery to the recipient is not confirmed",
    "Отправка не выполнена. Можно исправить причину и повторить": "Not sent. Fix the cause and retry",
    "Результат отправки неопределён. Требуется ручная проверка; повторная отправка заблокирована":
        "Sending outcome unknown. Manual verification required; resending is blocked",
    "Безопасность повторной отправки не подтверждена. Требуется ручная проверка; повтор заблокирован":
        "Safe resending is not confirmed. Manual verification required; retry is blocked",
    "Источник: ": "Source: ", "Состояние: ": "State: ", "Решение: ": "Decision: ",
    "Попытка SMTP: ": "SMTP attempt: ", " · результат: ": " · result: ",
    "Результат зафиксирован: ": "Result recorded: ", "Тип ошибки: ": "Error type: ", "Адресат: ": "Recipient: ",
    "Тема: {subject}\n\n{body}": "Subject: {subject}\n\n{body}",
    "Тема письма": "Subject", "Текст письма": "Letter body", "Получатель": "Recipient",
    "Выберите адресата": "Select a recipient", "Адресат не выбран": "No recipient selected",
    "Отложить": "Defer", "Отклонить": "Reject", "Повторить отправку": "Retry sending",
    "Согласовать и отправить": "Approve and send",
    "Действие не завершено. Обновите просмотр и проверьте сохранённое состояние; не повторяйте отправку при неопределённом результате.":
        "Action not completed. Refresh and check the saved state; do not resend when the outcome is unknown.",
    "Не удалось открыть базу знаний. Проверьте зависимости и локальный индекс.":
        "Could not open the knowledge base. Check dependencies and the local index.",
    "Построить индекс": "Build index", "Индексируются нормативные документы...": "Indexing regulatory documents...",
    "Индекс построен. Документов: {documents}, фрагментов: {chunks}.": "Index built. Documents: {documents}, chunks: {chunks}.",
    "Индексация не выполнена. Проверьте DOCX, зависимости и доступ к OpenAI.":
        "Indexing failed. Check DOCX files, dependencies and OpenAI access.",
    "Индекс: {availability}. Фрагментов: {chunks}.": "Index: {availability}. Chunks: {chunks}.",
    "доступен": "available", "отсутствует или пуст": "missing or empty",
    "Запрос к нормативным документам": "Search regulatory documents", "Найти в документах": "Search documents",
    "Поиск нормативных фрагментов...": "Searching regulatory excerpts...", "Фрагменты не найдены.": "No excerpts found.",
    "Поиск недоступен. Проверьте локальный индекс и доступ к OpenAI.": "Search unavailable. Check the local index and OpenAI access.",
    "Не указано": "Not specified", "Время недоступно": "Time unavailable",
    "Введите запрос для поиска.": "Enter a search query.",
    "Число результатов должно быть положительным.": "The result count must be positive.",
    "Индекс отсутствует. Нажмите «Построить индекс».": "Index missing. Click Build index.",
    "Индекс пуст. Нажмите «Построить индекс».": "Index empty. Click Build index.",
    "Модель embeddings изменилась. Перестройте индекс.": "The embedding model has changed. Rebuild the index.",
    "Не удалось прочитать почтовые данные. Проверьте сохранённые файлы.": "Could not read mail data. Check the saved files.",
    "Не удалось прочитать справочник адресатов.": "Could not read the recipient directory.",
    "Для отправки заполните SMTP_HOST, SMTP_USER, SMTP_PASSWORD и SMTP_FROM в .env.":
        "To send mail, set SMTP_HOST, SMTP_USER, SMTP_PASSWORD and SMTP_FROM in .env.",
    "SMTP_PORT должен быть числом от 1 до 65535.": "SMTP_PORT must be a number from 1 to 65535.",
    "Некорректный SMTP_HOST.": "Invalid SMTP_HOST.",
    "Некорректная временная отметка решения.": "Invalid decision timestamp.",
    "Письма не соответствуют завершённому анализу.": "Letters do not match a completed analysis.",
    "Некорректная принадлежность черновика графику.": "Invalid draft schedule reference.",
    "Некорректный черновик.": "Invalid draft.",
    "Нужен один черновик для каждого графика анализа.": "One draft is required for each analysed schedule.",
    "Файл решений повреждён или не соответствует письмам. Отправка заблокирована.":
        "The decisions file is corrupt or does not match the letters. Sending is blocked.",
    "Письмо не найдено в данном анализе.": "Letter not found in this analysis.",
    "Это письмо уже обработано. Повторная отправка и изменение решения недоступны.":
        "This letter has already been processed. Resending and decision changes are unavailable.",
    "Тема должна быть одной строкой, текст письма — строкой.": "The subject must be a single line and the letter body must be text.",
    "Выбранный адресат не найден в справочнике.": "The selected recipient was not found in the directory.",
    "Используйте явное согласование для отправки.": "Explicit approval is required to send.",
    "Для отправки выберите адресата, заполните тему и текст.": "Select a recipient and fill in the subject and body to send.",
    "Укажите один корректный email без имени, CC или BCC.": "Enter one valid email address without a name, CC or BCC.",
    "Некорректный справочник адресатов.": "Invalid recipient directory.",
    "Некорректная запись справочника.": "Invalid directory entry.",
    "Некорректный или повторяющийся ID адресата.": "Invalid or duplicate recipient ID.",
    "Заполните ФИО адресата одной строкой.": "Enter the recipient's full name on one line.",
    "Заполните email адресата.": "Enter the recipient's email address.", "Адресат не найден.": "Recipient not found.",
    "Некорректный идентификатор анализа.": "Invalid analysis identifier.",
    "Не удалось прочитать локальный JSON почтовых данных.": "Could not read the local mail data JSON.",
    "Почтовые данные сейчас изменяются другим запросом. Повторите просмотр позже.":
        "Mail data is being updated by another request. Try viewing it again later.",
    "Заполните тему письма одной строкой.": "Enter the subject on one line.", "Заполните текст письма.": "Enter the letter body.",
}

# RU is the base language; keeping the same keys makes missing translations testable.
TRANSLATIONS = {"RU": {key: key for key in EN}, "EN": EN}
TRANSLATIONS["RU"]["Project Intelligence"] = "Проектная аналитика"


def language():
    # Pure presentation tests and imports outside Streamlit use the base language.
    return st.session_state.get("ui_language", "RU") if get_script_run_ctx(suppress_warning=True) else "RU"


def tr(text, **values):
    translated = TRANSLATIONS.get(language(), TRANSLATIONS["RU"]).get(text, text)
    return translated.format(**values) if values else translated


def display_time(value):
    from src.presentation import format_moscow_time

    text = format_moscow_time(value)
    return tr(text).replace(" МСК", " MSK") if language() == "EN" else text


def regulatory_result_title(number, source, clause=None):
    """Shared display label; source names and provision metadata stay untouched."""
    title = tr("№ {number} — {source}", number=number, source=source)
    if clause:
        title += " · " + tr("Пункт {clause}", clause=clause)
    return title

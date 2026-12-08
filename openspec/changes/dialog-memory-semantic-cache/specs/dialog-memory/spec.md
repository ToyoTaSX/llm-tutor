# Spec Delta

## Purpose

Обеспечивает многоходовый диалог студента с ИИ-тьютором: хранение диалоговых сессий, ограниченное окно истории и преобразование уточняющих реплик в самостоятельный поисковый запрос без смешивания тем между разными диалогами.

## ADDED Requirements

### Requirement: Управление диалоговыми сессиями
The system SHALL group user questions into dialogs owned by the authenticated user and provide endpoints to list, inspect, and delete dialogs.

#### Scenario: Создание нового диалога
- **WHEN** пользователь отправляет вопрос без `dialog_id`
- **THEN** система создаёт новый диалог, принадлежащий этому пользователю, с заголовком на основе первого вопроса и возвращает его `dialog_id`

#### Scenario: Продолжение существующего диалога
- **WHEN** пользователь отправляет вопрос с `dialog_id` своего существующего диалога
- **THEN** новая запись вопроса и ответа привязывается к этому диалогу и обновляет время его последней активности

#### Scenario: Изоляция чужих диалогов
- **WHEN** пользователь обращается к `dialog_id`, принадлежащему другому пользователю, или к несуществующему `dialog_id`
- **THEN** система возвращает статус `404` и не раскрывает содержимое чужого диалога

### Requirement: Ограниченное окно диалоговой истории
The system SHALL restrict dialog context passed to query contextualization to at most the configured number of recent successful turns (`DIALOG_HISTORY_TURNS`, default 3) from the same dialog, truncating each prior answer to a bounded length.

#### Scenario: Длинный диалог не переполняет контекст
- **WHEN** в диалоге накоплено более `DIALOG_HISTORY_TURNS` успешных пар вопрос–ответ
- **THEN** для контекстуализации нового вопроса используются только последние `DIALOG_HISTORY_TURNS` успешных пар из этого диалога, а ответы с ошибкой исключаются

#### Scenario: Новый диалог не наследует прошлую тему
- **WHEN** пользователь начинает новый диалог после диалога на другую тему
- **THEN** история предыдущего диалога не передаётся в контекстуализацию

### Requirement: Контекстуализация уточняющих вопросов
The system SHALL rewrite follow-up questions into a standalone search query using the local LLM when the dialog has at least one prior successful turn, and MUST skip rewriting on the first turn of a dialog.

#### Scenario: Первый вопрос диалога без лишнего вызова LLM
- **WHEN** пользователь задаёт первый вопрос в новом диалоге
- **THEN** этап переформулирования не вызывается, `t_rewrite_ms` отсутствует, и в поиск идёт исходный текст вопроса

#### Scenario: Уточняющий вопрос переписывается в самостоятельный запрос
- **WHEN** пользователь задаёт уточняющий вопрос вроде «а почему?» или «а для 7B?» в диалоге с историей
- **THEN** локальная LLM формирует самостоятельный поисковый запрос с учётом темы последних реплик, и именно этот запрос используется для поиска и семантического кэша

#### Scenario: Безопасный отказ при сбое переформулирования
- **WHEN** вызов LLM для переформулирования завершается ошибкой или возвращает пустую строку
- **THEN** система использует исходный текст вопроса и продолжает построение ответа без прерывания

### Requirement: Лента диалога в интерфейсе чата
The system SHALL display a list of user dialogs in the sidebar with a "Новый диалог" action, render all turns of the active dialog sequentially, and show the rewritten query when contextualization was applied.

#### Scenario: Переключение между диалогами
- **WHEN** пользователь выбирает диалог в боковой панели или нажимает «Новый диалог»
- **THEN** центральная область отображает полную переписку выбранного диалога или очищается для нового диалога, а правая панель показывает источники выбранной реплики

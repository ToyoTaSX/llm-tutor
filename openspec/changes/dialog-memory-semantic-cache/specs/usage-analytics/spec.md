# Spec Delta

## ADDED Requirements

### Requirement: Журналирование диалоговой памяти и семантического кэша
The system SHALL store `dialog_id`, `rewritten_query`, `t_rewrite_ms`, `cache_hit`, and `cache_score` for each `qa_log` entry and expose them in history, dialog, and lecturer log detail responses.

#### Scenario: Запись деталей кэша и переформулирования в журнал
- **WHEN** вопрос обработан с переформулированием и/или попаданием в семантический кэш
- **THEN** запись в `qa_log` и ответ `GET /api/stats/log/{qa_id}` содержат `dialog_id`, `rewritten_query`, `t_rewrite_ms`, `cache_hit` и `cache_score`

### Requirement: Сводка и управление семантическим кэшем в статистике лектора
The system SHALL include cache hit count and cache hit rate for `course`-mode answers in `GET /api/stats/summary`, support filtering the lecturer log by cache hits (`filter=cached`), and provide a cache control block with a "Очистить кэш" button in the lecturer stats UI.

#### Scenario: Просмотр доли попаданий в кэш и очистка кэша
- **WHEN** лектор открывает страницу «Статистика» и нажимает «Очистить кэш»
- **THEN** отображаются текущее число записей в кэше и доля попаданий, а после нажатия кэш очищается и счётчик обнуляется

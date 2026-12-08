# Spec Delta

## ADDED Requirements

### Requirement: Поддержка диалогового контекста и семантического кэша в конвейере ответа
The system SHALL accept an optional `dialog_id` in `POST /api/ask`, execute dialog contextualization before semantic cache lookup, reuse the computed query embedding for lecture search on cache miss, and emit SSE metadata (`dialog_id`, `rewritten_query`, `t_rewrite_ms`, `cache_hit`, `cache_score`) before or with completion.

#### Scenario: Попадание в кэш при потоковом запросе
- **WHEN** `POST /api/ask` в режиме `course` находит подходящую запись в семантическом кэше
- **THEN** поток SSE отправляет событие `meta` с `cache_hit=true` и `cache_score`, события `sources`, `token` с текстом кэшированного ответа и `done` с `t_llm_ms=0` и `dialog_id`

#### Scenario: Уточняющий вопрос с переформулированием
- **WHEN** `POST /api/ask` вызывается с `dialog_id` диалога, в котором есть предыдущие реплики
- **THEN** поток SSE отправляет событие `meta` с `dialog_id`, `rewritten_query` и `t_rewrite_ms`, а поиск выполняется по `rewritten_query`

### Requirement: Отображение метаданных кэша и переформулирования в интерфейсе ответа
The system SHALL display a cache badge with similarity percentage when an answer was served from the semantic cache, and show the rewritten search query when dialog contextualization was applied.

#### Scenario: Просмотр ответа из кэша в чате
- **WHEN** ответ получен с `cache_hit=true`
- **THEN** карточка ответа отображает бейдж «Из кэша» с процентом сходства и фактическим временем ответа

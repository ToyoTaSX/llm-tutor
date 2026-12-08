# Spec Delta

## Purpose

Обеспечивает семантический кэш ответов в режиме «Только курс» на основе векторной близости вопросов, сокращая время ответа на повторные и перефразированные запросы с контролем порога сходства, времени жизни и актуальности корпуса лекций.

## ADDED Requirements

### Requirement: Поиск и выдача ответа из семантического кэша
The system SHALL check the semantic cache for `course`-mode queries before running lecture retrieval and LLM generation, returning the cached answer and sources when cosine similarity is at least `CACHE_THRESHOLD` and the entry is within `CACHE_TTL_S`.

#### Scenario: Попадание в кэш по перефразированному вопросу
- **WHEN** в режиме «Только курс» поступает вопрос, косинусное сходство которого с неистёкшей записью кэша `>= CACHE_THRESHOLD`
- **THEN** система возвращает сохранённый ответ и источники без вызова LLM, помечает ответ флагом `cache_hit=true` и передаёт `cache_score`

#### Scenario: Разные по смыслу вопросы не склеиваются
- **WHEN** поступает вопрос, косинусное сходство которого со всеми записями кэша меньше `CACHE_THRESHOLD`
- **THEN** система фиксирует промах кэша и выполняет обычный RAG-поиск и генерацию ответа

#### Scenario: Режим «Курс + интернет» не использует кэш
- **WHEN** пользователь задаёт вопрос в режиме `web`
- **THEN** семантический кэш не опрашивается и не пополняется

### Requirement: Правила записи в семантический кэш
The system SHALL store in the semantic cache only successful `course`-mode answers with `no_answer=false`, keyed by the standalone query vector, along with answer text, lecture sources, creation time, and expiration time.

#### Scenario: Успешный ответ по курсу кэшируется
- **WHEN** запрос в режиме `course` завершается со статусом `ok` и `no_answer=false` при промахе кэша
- **THEN** система сохраняет вектор самостоятельного запроса, ответ и источники в кэш с временем жизни `CACHE_TTL_S`

#### Scenario: Ошибки и отказы не кэшируются
- **WHEN** генерация завершилась ошибкой или модель ответила «Эта тема в курсе не разбиралась» (`no_answer=true`)
- **THEN** запись в семантический кэш не добавляется

### Requirement: Срок жизни и инвалидация кэша при изменении лекций
The system SHALL ignore expired cache entries past `CACHE_TTL_S` and MUST clear the semantic cache whenever the lecture corpus changes (document indexing completion, reindexing, or deletion).

#### Scenario: Истёкшая запись не возвращается
- **WHEN** время жизни записи в кэше (`expires_at`) меньше текущего времени
- **THEN** запись не считается попаданием, и система генерирует новый ответ

#### Scenario: Очистка кэша после изменения лекций
- **WHEN** лектор загружает, переиндексирует (до статуса `ready`) или удаляет документ лекции
- **THEN** семантический кэш очищается, и следующий аналогичный вопрос генерируется заново по обновлённому корпусу

### Requirement: Управление и наблюдаемость кэша для лектора
The system SHALL provide lecturer-only endpoints to inspect cache statistics (`GET /api/cache/stats`) and manually clear the cache (`DELETE /api/cache`), returning `403` for students.

#### Scenario: Лектор просматривает и очищает кэш
- **WHEN** лектор запрашивает `GET /api/cache/stats` или вызывает `DELETE /api/cache`
- **THEN** система возвращает число записей, настройки порога/TTL и долю попаданий, либо очищает кэш и подтверждает операцию

#### Scenario: Студенту запрещено управление кэшем
- **WHEN** пользователь с ролью `student` обращается к `GET /api/cache/stats` или `DELETE /api/cache`
- **THEN** система возвращает статус `403`

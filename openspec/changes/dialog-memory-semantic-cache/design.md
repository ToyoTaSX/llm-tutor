# Design

## Context

Приложение «ИИ-тьютор по лекциям» построено на FastAPI + SQLite + Qdrant + локальном `llama-server` (`Qwen2.5-3B-Instruct-Q4_K_M`) + `BGE-M3` (`dense` 1024-dim + `sparse`) + React/Vite/TypeScript. Сейчас каждый запрос `POST /api/ask` обрабатывается изолированно и всегда вызывает поиск в Qdrant и генерацию LLM. Мотивация и состав изменений описаны в `proposal.md`, требования — в `specs/*/spec.md`.

## Goals / Non-Goals

**Goals:**
- Реализовать диалоговую память (Вариант Г) и семантический кэш (Вариант В) на существующем стеке без добавления новых ML-моделей и сервисов.
- Гарантировать строгую изоляцию диалогов (по `user_id` и `dialog_id`) и отсутствие ложных склеиваний коротких реплик в кэше.
- Сохранить совместимость режима «Курс + интернет» (MCP) и всех существующих тестов.
- Обеспечить воспроизводимые эксперименты в `scripts/eval.py` для сравнения с базовой версией.

**Non-Goals:**
- Кэширование ответов режима `web` («Курс + интернет»).
- Миграция существующих SQLite-томов (при локальном обновлении выполняется `docker compose down -v`, как в ЛР 7).
- Передача полной истории диалога в финальный промпт генерации ответа (используется контекстуализация запроса в `standalone_query`, чтобы не ломать цитирование `[L*]` у 3B-модели).

## Decisions

### D1. Порядок конвейера: Контекстуализация (Г) → Эмбеддинг → Кэш (В) → RAG
1. Если передан `dialog_id` и в диалоге есть ≥ 1 завершённой успешной реплики (`status="ok"`), вызывается `rewrite_query(question, history)` → `standalone_query` (замеряется `t_rewrite_ms`). На 1-й реплике диалога этап пропускается (`rewritten_query = None`, `t_rewrite_ms = None`).
2. `BGE-M3` кодирует `standalone_query` **один раз** (`dense`, `sparse`).
3. Если `mode == "course"` и `cache_enabled`: проверяется семантический кэш по `dense`.
   - При попадании (`score >= threshold` и `expires_at > now`): возвращаются кэшированные `sources` и `answer` без поиска по лекциям и без вызова LLM (`t_llm_ms = 0`, `cache_hit = True`, `cache_score = score`).
   - При промахе: уже вычисленные `dense` и `sparse` передаются в `store.search(...)`, запускается генерация LLM. После успешного завершения (`status == "ok"` и `not no_answer`) запись сохраняется в кэш.

*Альтернатива:* проверять кэш до контекстуализации. Отклонено: короткие уточнения («а почему?») склеивались бы между разными темами.

### D2. Переформулирование запроса (`app/rag/llm.py`, `app/rag/prompt.py`)
- В `LlamaClient` добавляется нестриминговый метод `complete(messages, temperature=0.0, max_tokens=100) -> str`.
- Окно истории ограничено `DIALOG_HISTORY_TURNS = 3` последними успешными парами `(question, answer[:DIALOG_ANSWER_CHARS])` (по умолчанию `350` символов), отсортированными хронологически.
- Системный промпт `SYSTEM_PROMPT_REWRITE` просит переписать последнюю реплику студента в один короткий самостоятельный вопрос на русском языке, **не отвечая на него**; если вопрос уже самостоятельный — вернуть его почти без изменений.
- Защита от сбоев 3B-модели: если `complete()` упал, вернул пустую строку или подозрительно длинный текст (`> 400` символов, признак того, что модель начала отвечать вместо переписывания), используется исходный `question`.

### D3. Хранилище семантического кэша (`app/rag/cache.py`)
- Отдельная коллекция Qdrant `semantic_cache` (`CACHE_COLLECTION`, 1024-dim `COSINE`, только `dense`).
- Payload точки: `question` (standalone), `answer`, `sources` (список словарей с `label`, `doc_id`, `doc_title`, `chunk_no`, `score`, `text`), `created_at` (unix timestamp float), `expires_at` (unix timestamp float).
- Поиск: `query_points(..., limit=1, score_threshold=threshold, query_filter=Range(expires_at > now))` — фильтрация по TTL выполняется прямо в Qdrant; просроченные записи не возвращаются.
- Инвалидация: `cache.clear()` пересоздаёт/очищает коллекцию `semantic_cache`. Вызывается автоматически:
  1. В `Indexer._finish()` при `status == "ready"` (новая лекция или переиндексация завершена).
  2. В `DELETE /api/documents/{doc_id}` после удаления документа.
  3. Вручную лектором через `DELETE /api/cache`.
- По умолчанию: `CACHE_ENABLED=true`, `CACHE_THRESHOLD=0.93`, `CACHE_TTL_S=86400`.
- В тестах используется `FakeSemanticCache` (в памяти с честным расчётом косинусного сходства и TTL), инжектируемый через `Components.cache`.

*Альтернатива:* хранить векторы кэша в SQLite как BLOB и считать numpy-скалярное произведение. Отклонено: Qdrant уже запущен в `docker-compose.yml`, поддерживает нативную фильтрацию по `expires_at` и не требует отдельного кода линейного сканирования.

### D4. Схема БД (`app/models.py`)
- Новая таблица `dialogs`:
  - `id: int` (PK)
  - `user_id: int` (FK `users.id`, `ON DELETE CASCADE`, index)
  - `title: str(255)` (первые ~80 символов первого вопроса)
  - `created_at: datetime`, `updated_at: datetime` (index)
- Новые колонки в `qa_log`:
  - `dialog_id: int | None` (FK `dialogs.id`, `ON DELETE CASCADE`, index)
  - `rewritten_query: Text | None`
  - `t_rewrite_ms: int | None`
  - `cache_hit: bool` (default `False`)
  - `cache_score: float | None`

### D5. API и SSE-протокол (`app/routers/dialogs.py`, `app/routers/cache.py`, `app/routers/ask.py`)
- `AskBody` получает `dialog_id: int | None = None`.
  - Если `dialog_id` задан: проверяется `Dialog.id == dialog_id` и `Dialog.user_id == user.id`, иначе `404`.
  - Если `dialog_id` не задан: создаётся новый `Dialog` с `title = question[:80]`.
- Новое SSE-событие `meta` (отправляется сразу после контекстуализации/проверки кэша):
  `{"dialog_id": int, "rewritten_query": str | null, "t_rewrite_ms": int | null, "cache_hit": bool, "cache_score": float | null}`.
- Событие `done` дополнительно включает `dialog_id`, `rewritten_query`, `t_rewrite_ms`, `cache_hit`, `cache_score`.
- Новые роутеры:
  - `GET /api/dialogs?page=1&limit=30` — список диалогов текущего пользователя (id, title, created_at, updated_at, turns_count, last_mode).
  - `GET /api/dialogs/{dialog_id}` — метаданные диалога + список всех его `qa_full` в хронологическом порядке.
  - `DELETE /api/dialogs/{dialog_id}` — удаление диалога владельцем.
  - `GET /api/cache/stats` (lecturer) — `enabled`, `entries`, `threshold`, `ttl_s`, `hits_total`, `course_total`, `hit_rate`.
  - `DELETE /api/cache` (lecturer) — очистка кэша, возвращает `{"ok": true, "cleared": int}`.
- В `GET /api/stats/summary` добавляются `cache_hits` и `cache_hit_rate` (по `course`-ответам со статусом `ok`). В `GET /api/stats/log` добавляется `filter=cached`.

### D6. Интерфейс (`frontend/src/`)
- Маршруты: `/`, `/d/:dialogId` (активный диалог), сохраняется `/qa/:id` для обратной совместимости (перенаправляет или открывает запись).
- Левая колонка `Chat.tsx`: кнопка «Новый диалог» и список диалогов с числом сообщений и датой. При наведении — кнопка удаления диалога.
- Центральная область: лента всех реплик текущего диалога сверху вниз + активная стримящаяся реплика внизу. Клик по любой реплике в ленте выбирает её источники для правой панели `SourcesPanel` (по умолчанию выбрана последняя).
- В `QaView`:
  - Если `rewritten_query` отличается от `question` — компактная строка «Поисковый запрос: …» под вопросом.
  - Если `cache_hit === true` — зелёный бейдж «Из кэша (96%)» рядом с метаданными ответа.
- В `Stats.tsx`:
  - Карточка/строка «Попадания в кэш» (`hit_rate` и число записей) + кнопка «Очистить кэш» (с подтверждением/обновлением счётчика).
  - В фильтре журнала добавляется «Из кэша», а в деталях записи — блок «Память и кэш» (`dialog_id`, `rewritten_query`, `t_rewrite_ms`, `cache_hit`, `cache_score`).

### D7. Скрипт оценки и контрольные наборы (`backend/scripts/`)
- `questions_dialogs.csv` (`dialog_id;turn;type;question;reference`): 5 цепочек по 3–4 вопроса (16–18 реплик):
  1. Квантизация и вес моделей (8B Q4 → «а сколько для 7B?» → «почему Q4 занимает меньше памяти?» → «а какая потеря качества?»).
  2. KV-кэш (что такое → «зачем он нужен при генерации?» → «почему он растёт с длиной контекста?»).
  3. RAG и чанкинг (как работает RAG → «какой размер чанка рекомендуется?» → «зачем нужно перекрытие?»).
  4. Ловушка + уточнение (что такое LoRA в курсе → «а чем она отличается от полного обучения?»).
  5. Проверка изоляции: новая цепочка в другом `dialog_id` сразу после предыдущей («а зачем он нужен?» или короткий переход на новую тему — проверка, что контекст чужого диалога не подмешивается).
- `questions_cache.csv` (`id;group;pair_id;expected_hit;question;reference`):
  - `seed` (8 базовых вопросов по курсу — прогрев кэша);
  - `paraphrase` (8 перефразировок тех же вопросов — `expected_hit=1`);
  - `contrast` (8 контрастных вопросов с близкой лексикой, но другим смыслом — `expected_hit=0`, например 7B vs 14B, top-K vs top-P, что такое KV-кэш vs как уменьшить KV-кэш, RAG vs fine-tuning).
- В `scripts/eval.py` добавляются режимы:
  - `--eval-dialogs [--no-memory]` — последовательный прогон цепочек с передачей истории диалога (или без неё для базовой линии), запись CSV и сводка.
  - `--eval-cache [--threshold 0.93]` — очистка временной тестовой коллекции кэша, прогон `seed` → `paraphrase` → `contrast`, подсчёт `hit_rate`, `speedup` (среднее время MISS / HIT), `false_positives`, а также опция `--thresholds 0.88,0.91,0.93,0.95` для подбора оптимального порога.

## Risks / Trade-offs

- **[Ложные попадания кэша на вопросах с разными числами/терминами]** (например, «7B в Q4» vs «14B в Q4» у BGE-M3 часто имеют cosine ~0.91–0.95) → Вынесение `CACHE_THRESHOLD` в `.env`, прогон `--eval-cache --thresholds` на контрастных парах для выбора рабочего порога и честный разбор таких случаев в отчёте.
- **[3B-модель отвечает на вопрос вместо переформулирования]** → Жёсткий системный промпт `temperature=0`, `max_tokens=100`, и fallback на исходный `question`, если результат пустой или длиннее 400 символов.
- **[Дополнительная задержка на переформулировании]** → Пропуск rewrite на 1-м вопросе диалога (+0 мс); на последующих вопросах короткий вывод (~15–30 токенов) добавляет ~150–350 мс, что явно измеряется в `t_rewrite_ms`.
- **[Устаревание кэша при изменении лекций]** → Автоматическая очистка кэша в `Indexer._finish` (при `status="ready"`) и при `DELETE /api/documents/{id}`, плюс TTL (`CACHE_TTL_S`) и ручная кнопка очистки у лектора.

## Migration Plan

1. Обновить `.env` по `.env.example` (новые переменные имеют значения по умолчанию, поэтому старый `.env` также будет работать).
2. Пересобрать и перезапустить стек на чистом томе БД: `docker compose down -v && docker compose up -d --build`.
3. Зарегистрировать лектора, дождаться индексации демо-корпуса `course.txt`, прогнать `pytest` и `scripts/eval.py`.

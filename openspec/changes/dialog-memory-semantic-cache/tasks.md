# Tasks

## 1. Конфигурация, модель данных и семантический кэш (design D3, D4; spec semantic-cache)

- [x] 1.1 Добавить в `backend/app/config.py` настройки `dialog_history_turns=3`, `dialog_answer_chars=350`, `cache_enabled=True`, `cache_threshold=0.93`, `cache_ttl_s=86400`, `cache_collection="semantic_cache"` и задокументировать их в `.env.example`; проверить pytest: настройки загружаются со значениями по умолчанию и переопределяются через env
- [x] 1.2 Добавить таблицу `Dialog` и поля `dialog_id`, `rewritten_query`, `t_rewrite_ms`, `cache_hit`, `cache_score` в `QaLog` (`backend/app/models.py`); проверить pytest: схема создаётся на чистой SQLite-базе, каскадное удаление диалога удаляет связанные `QaLog`
- [x] 1.3 Реализовать `QdrantSemanticCache` (`backend/app/rag/cache.py`): `ensure_collection`, `lookup(dense, threshold)` с фильтрацией по `expires_at > now`, `put(question, dense, answer, sources, ttl_s)`, `clear()`, `count()`, а также `FakeSemanticCache` в `tests/conftest.py`; проверить pytest: попадание выше порога, промах ниже порога, истечение TTL, очистка `clear()`
- [x] 1.4 Интегрировать кэш в `app/main.py` (`Components.cache`, инициализация коллекции при старте) и автоматическую очистку кэша при изменении лекций в `Indexer._finish()` (`status="ready"`) и `DELETE /api/documents/{doc_id}`; проверить pytest: индексация или удаление документа очищает кэш

## 2. Диалоговая память и обновлённый конвейер RAG (design D1, D2; spec dialog-memory, rag-qa)

- [x] 2.1 Добавить нестриминговый метод `complete(messages, temperature=0.0, max_tokens=100)` в `LlamaClient` (`backend/app/rag/llm.py`) и промпт контекстуализации `SYSTEM_PROMPT_REWRITE` + `build_rewrite_messages(question, history, max_answer_chars)` в `backend/app/rag/prompt.py`; проверить pytest: формат промпта, ограничение окна и обрезка ответов
- [x] 2.2 Обновить `RagEngine` (`backend/app/rag/engine.py`): добавить `rewrite_query(question, history)` с fallback при ошибке/пустом/слишком длинном ответе и обновить `answer_events(question, ready_ids, mode="course", history=None, use_cache=True)` в порядке контекстуализация → один вызов `embedder.encode` → проверка кэша (только `course`) → гибридный поиск + генерация → запись в кэш (только `ok` и `not no_answer`), с событием `meta`; проверить pytest: 1-й вопрос без rewrite, уточняющий вопрос с rewrite, cache hit без вызова LLM, cache miss с переиспользованием эмбеддинга, `mode="web"` не трогает кэш, `no_answer` не кэшируется

## 3. API диалогов, кэша и обновлённая статистика (design D5; spec dialog-memory, semantic-cache, usage-analytics)

- [x] 3.1 Реализовать `backend/app/routers/dialogs.py` (`GET /api/dialogs`, `GET /api/dialogs/{dialog_id}`, `DELETE /api/dialogs/{dialog_id}`) и подключить в `app/main.py`; проверить pytest: список своих диалогов, полная лента, удаление, изоляция чужих диалогов (404)
- [x] 3.2 Обновить `POST /api/ask` (`backend/app/routers/ask.py`): приём `dialog_id`, создание/проверка владельца диалога, выборка последних `DIALOG_HISTORY_TURNS` успешных пар из БД, передача SSE-события `meta` и новых полей в `done`, сохранение `dialog_id`, `rewritten_query`, `t_rewrite_ms`, `cache_hit`, `cache_score` в `QaLog`; проверить pytest: сквозная цепочка из 3 вопросов в одном диалоге, изоляция чужого `dialog_id` (404), попадание в кэш на повторном вопросе
- [x] 3.3 Реализовать `backend/app/routers/cache.py` (`GET /api/cache/stats`, `DELETE /api/cache`, только лектор) и обновить `backend/app/routers/history.py` (`qa_full`) и `backend/app/routers/stats.py` (`cache_hits`, `cache_hit_rate`, `filter=cached`); проверить pytest: студент получает 403 на `/api/cache/*`, лектор видит статистику и очищает кэш, фильтр `cached` работает

## 4. Интерфейс чата и статистики лектора (design D6; spec dialog-memory, rag-qa, usage-analytics)

- [x] 4.1 Обновить типы и SSE-клиент в `frontend/src/api.ts` и `frontend/src/sse.ts` (`DialogItem`, `DialogDetail`, `CacheStats`, `dialog_id` в `askStream`, обработчик `onMeta`, новые поля `QaFull`); проверить: `npm run build` (TypeScript) проходит без ошибок
- [x] 4.2 Перевести `frontend/src/pages/Chat.tsx`, `frontend/src/App.tsx` и `frontend/src/components/QaView.tsx` на ленту диалогов: слева список диалогов + кнопка «Новый диалог» + удаление диалога, в центре лента сообщений диалога с выбором активной реплики для `SourcesPanel`, отображение «Поисковый запрос: …» и бейджа «Из кэша (XX%)»; проверить: `npm run build` проходит без ошибок
- [x] 4.3 Обновить `frontend/src/pages/Stats.tsx`: карточка/блок семантического кэша с числом записей, долей попаданий и кнопкой «Очистить кэш», фильтр журнала «Из кэша» и блок «Память и кэш» в деталях записи; проверить: `npm run build` проходит без ошибок
- [x] 4.4 Обновить `README.md`: описать диалоговую память, семантический кэш, новые настройки `.env` и команды прогона экспериментов ЛР 8; проверить: команды из README соответствуют фактическому CLI

## 5. Контрольные наборы и скрипт оценки (design D7; spec quality-eval)

- [x] 5.1 Составить `backend/scripts/questions_dialogs.csv` (5 цепочек по 3–4 вопроса, включая проверку изоляции тем между диалогами) и `backend/scripts/questions_cache.csv` (`seed`, `paraphrase`, `contrast` — не менее 8 базовых, 8 перефразировок и 8 контрастных пар); проверить: парсер читает оба файла без ошибок
- [x] 5.2 Расширить `backend/scripts/eval.py` режимами `--eval-dialogs [--no-memory]` и `--eval-cache [--threshold / --thresholds]` и сводными таблицами (`--summarize-dialogs`, `--summarize-cache`), добавить юнит-тесты в `backend/tests/test_eval.py`; проверить pytest: расчёт метрик hit rate, speedup, false positives и точности по цепочкам зелёный

## 6. Интеграционная проверка и прогоны на живом стенде

- [x] 6.1 Пересобрать и поднять стенд на чистых данных (`docker compose down -v && docker compose up -d --build`), прогнать весь `pytest` внутри контейнера `backend` и проверить, что все тесты зелёные
- [x] 6.2 Прогнать `scripts/eval.py --eval-dialogs` (без памяти и с памятью) и `scripts/eval.py --eval-cache` (включая подбор порогов на контрастных парах, тест TTL и очистку после изменения лекции), сохранить CSV-результаты в `eval_results/lab8/` и проверить сводные таблицы
- [x] 6.3 Проверить сквозной сценарий в браузере (или через API + UI): цепочка из 3–4 уточняющих вопросов, переключение на новый диалог без смешивания тем, попадание в кэш с бейджем «Из кэша» и ручная очистка кэша у лектора

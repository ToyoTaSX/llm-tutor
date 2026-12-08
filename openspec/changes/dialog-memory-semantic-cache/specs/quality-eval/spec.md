# Spec Delta

## ADDED Requirements

### Requirement: Оценка диалоговой памяти на контрольных цепочках
The system SHALL support evaluating multi-turn dialog chains from `questions_dialogs.csv` in `scripts/eval.py` in both baseline (memory off) and dialog-memory (memory on) modes, recording rewritten queries, rewrite latency, total latency, and LLM call counts.

#### Scenario: Сравнительный прогон цепочек диалогов
- **WHEN** запускается `python scripts/eval.py --eval-dialogs --questions scripts/questions_dialogs.csv` с памятью и без памяти
- **THEN** формируются CSV-отчёты с `dialog_id`, `turn`, `question`, `rewritten_query`, `answer`, `t_rewrite`, `t_total`, `llm_calls` и пустой колонкой разметки `correct`, а сводка сравнивает точность и задержку

### Requirement: Оценка семантического кэша на повторах и контрастных парах
The system SHALL support evaluating the semantic cache from `questions_cache.csv` in `scripts/eval.py`, measuring hit rate, latency speedup, and false positive rate on contrasting question pairs across configurable thresholds.

#### Scenario: Прогон набора семантического кэша
- **WHEN** запускается `python scripts/eval.py --eval-cache --questions scripts/questions_cache.csv --threshold 0.93`
- **THEN** скрипт прогоняет блок прогрева, блок перефразировок и блок контрастных пар, сохраняет CSV с `expected_hit`, `cache_hit`, `cache_score`, `t_total` и выводит сводку по hit rate, ускорению и числу ложных попаданий

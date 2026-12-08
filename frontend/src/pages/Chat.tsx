import { KeyboardEvent, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowUp, Plus, Square, MessageSquareDashed, Globe, BookOpen, Trash2, MessageSquare } from "lucide-react";
import { api, DialogDetail, DialogItem, fmtDate, Mode, Page, post, QaFull, Source, WebSource } from "../api";
import { askStream } from "../sse";
import QaView from "../components/QaView";
import SourcesPanel, { citedLabels, lectureLabel, useSourcesCollapsed, WebState } from "../components/SourcesPanel";
import { useHealth } from "../components/Layout";

const MAX_LEN = 2000;

interface LiveTurn {
  question: string;
  rewrittenQuery: string | null;
  tRewriteMs: number | null;
  cacheHit: boolean;
  cacheScore: number | null;
  answer: string;
  sources: Source[];
  mode: Mode;
  webSources: WebSource[] | null;
  webState: WebState;
  waiting: boolean;
  streaming: boolean;
  error: string | null;
  qaId: number | null;
  dialogId: number | null;
  noAnswer: boolean;
  rating: number | null;
  timing: {
    t_rewrite_ms?: number | null;
    t_search_ms: number | null;
    t_llm_ms: number | null;
    t_mcp_ms: number | null;
    t_total_ms: number | null;
  } | null;
}

const MODES: { id: Mode; label: string; icon: typeof Globe; hint: string }[] = [
  { id: "course", label: "Только курс", icon: BookOpen, hint: "Ответ только по фрагментам лекций" },
  { id: "web", label: "Курс + интернет", icon: Globe, hint: "Лекции и до 3 результатов веб-поиска через MCP" },
];

function pluralTurns(n: number): string {
  const m10 = n % 10;
  const m100 = n % 100;
  if (m10 === 1 && m100 !== 11) return `${n} вопрос`;
  if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return `${n} вопроса`;
  return `${n} вопросов`;
}

function DialogsColumn({
  selectedDialogId,
  busy,
  onNew,
  onDelete,
}: {
  selectedDialogId: number | null;
  busy: boolean;
  onNew(): void;
  onDelete(id: number): void;
}) {
  const nav = useNavigate();
  const q = useInfiniteQuery({
    queryKey: ["dialogs"],
    queryFn: ({ pageParam }) => api<Page<DialogItem>>(`/api/dialogs?page=${pageParam}&limit=30`),
    initialPageParam: 1,
    getNextPageParam: (last) => (last.page * last.limit < last.total ? last.page + 1 : undefined),
  });
  const items = q.data?.pages.flatMap((p) => p.items) ?? [];
  return (
    <aside className="flex w-64 shrink-0 flex-col border-r border-line bg-panel">
      <div className="p-3">
        <button
          onClick={onNew}
          disabled={busy}
          className="btn w-full justify-center border border-line bg-panel2 text-fg hover:bg-hover disabled:opacity-50"
        >
          <Plus size={16} /> Новый диалог
        </button>
      </div>
      <div className="label px-4 pb-2">Диалоги</div>
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        {q.isLoading && <div className="px-2 text-xs text-dim">Загрузка…</div>}
        {!q.isLoading && items.length === 0 && <div className="px-2 text-xs text-dim">Пока нет диалогов</div>}
        {items.map((it) => (
          <div
            key={it.id}
            className={`group relative mb-0.5 rounded-md ${
              selectedDialogId === it.id ? "bg-hover text-fg" : "text-muted hover:bg-panel2 hover:text-fg"
            }`}
          >
            <button
              onClick={() => !busy && nav(`/d/${it.id}`)}
              className="block w-full px-2.5 py-2 pr-8 text-left"
            >
              <div className="line-clamp-2 text-[13px] leading-snug">{it.title}</div>
              <div className="mt-1 flex items-center gap-2 text-[11px] text-dim">
                <span className="font-mono">{fmtDate(it.updated_at)}</span>
                <span className="flex items-center gap-0.5">
                  <MessageSquare size={10} /> {pluralTurns(it.turns_count)}
                </span>
                {it.last_mode === "web" && <Globe size={11} className="text-muted" aria-label="Курс + интернет" />}
              </div>
            </button>
            <button
              type="button"
              title="Удалить диалог"
              disabled={busy}
              onClick={(e) => {
                e.stopPropagation();
                onDelete(it.id);
              }}
              className="absolute right-1.5 top-2 hidden rounded p-1 text-dim hover:bg-bg hover:text-bad group-hover:block"
            >
              <Trash2 size={13} />
            </button>
          </div>
        ))}
        {q.hasNextPage && (
          <button
            onClick={() => q.fetchNextPage()}
            className="btn-ghost w-full justify-center text-xs"
            disabled={q.isFetchingNextPage}
          >
            Показать ещё
          </button>
        )}
      </div>
    </aside>
  );
}

export default function Chat() {
  const { dialogId: dialogIdParam, id: qaIdParam } = useParams();
  const routeDialogId = dialogIdParam ? Number(dialogIdParam) : null;
  const legacyQaId = qaIdParam ? Number(qaIdParam) : null;

  const nav = useNavigate();
  const qc = useQueryClient();
  const { data: health } = useHealth();
  const [collapsed, setCollapsed] = useSourcesCollapsed();
  const [live, setLive] = useState<LiveTurn | null>(null);
  const [input, setInput] = useState("");
  const [mode, setMode] = useState<Mode>("course");
  const [selectedTurnId, setSelectedTurnId] = useState<number | "live" | null>(null);
  const [activeCite, setActiveCite] = useState<string | null>(null);
  const [pulse, setPulse] = useState(0);
  const [ratingBusy, setRatingBusy] = useState<number | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  // Обратная совместимость маршрута /qa/:id -> перенаправляем в диалог, если есть dialog_id
  const legacyQa = useQuery({
    queryKey: ["qa", legacyQaId],
    queryFn: () => api<QaFull>(`/api/history/${legacyQaId}`),
    enabled: legacyQaId !== null,
  });

  useEffect(() => {
    if (legacyQa.data?.dialog_id) {
      nav(`/d/${legacyQa.data.dialog_id}`, { replace: true });
    }
  }, [legacyQa.data, nav]);

  const dialog = useQuery({
    queryKey: ["dialog", routeDialogId],
    queryFn: () => api<DialogDetail>(`/api/dialogs/${routeDialogId}`),
    enabled: routeDialogId !== null,
  });

  useEffect(() => () => abortRef.current?.abort(), []);
  useEffect(() => {
    setActiveCite(null);
    setSelectedTurnId(null);
  }, [routeDialogId, legacyQaId]);

  const turns: QaFull[] = useMemo(() => {
    if (routeDialogId !== null) return dialog.data?.turns ?? [];
    if (legacyQaId !== null && legacyQa.data && !legacyQa.data.dialog_id) return [legacyQa.data];
    return [];
  }, [routeDialogId, dialog.data, legacyQaId, legacyQa.data]);

  // Активная реплика для правой панели SourcesPanel (выбранная кликом или последняя)
  const panelTurn = useMemo(() => {
    if (live && (selectedTurnId === "live" || selectedTurnId === null)) {
      return {
        answer: live.answer,
        sources: live.sources,
        webSources: live.mode === "web" ? live.webSources : null,
        webState: live.mode === "web" ? live.webState : null,
        waiting: live.waiting,
      };
    }
    const chosen =
      (typeof selectedTurnId === "number" ? turns.find((t) => t.id === selectedTurnId) : null) ??
      (turns.length > 0 ? turns[turns.length - 1] : null);
    if (!chosen) return null;
    return {
      answer: chosen.answer,
      sources: chosen.sources,
      webSources: chosen.mode === "web" ? chosen.web_sources : null,
      webState: (chosen.mode === "web" ? chosen.mcp_status : null) as WebState,
      waiting: false,
    };
  }, [live, selectedTurnId, turns]);

  const panelCited = useMemo(() => citedLabels(panelTurn?.answer ?? ""), [panelTurn?.answer]);
  const busy = !!live && (live.waiting || live.streaming);
  const notReady =
    !health || health.llm !== "ready" || health.embedder !== "ready" ? true : health.documents_ready === 0;
  const notReadyText = !health
    ? ""
    : health.documents_ready === 0
      ? "Лекции ещё не загружены"
      : health.llm !== "ready" || health.embedder !== "ready"
        ? "Модель загружается…"
        : "";

  useEffect(() => {
    if (busy) scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight });
  }, [live?.answer, busy]);

  const currentDialogId = routeDialogId ?? live?.dialogId ?? null;

  const send = () => {
    const q = input.trim();
    if (!q || q.length > MAX_LEN || busy || notReady) return;
    setInput("");
    setActiveCite(null);
    setSelectedTurnId("live");
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    const targetDialogId = routeDialogId;

    setLive({
      question: q,
      rewrittenQuery: null,
      tRewriteMs: null,
      cacheHit: false,
      cacheScore: null,
      answer: "",
      sources: [],
      mode,
      webSources: null,
      webState: null,
      waiting: true,
      streaming: false,
      error: null,
      qaId: null,
      dialogId: targetDialogId,
      noAnswer: false,
      rating: null,
      timing: null,
    });
    const upd = (f: (l: LiveTurn) => LiveTurn) => setLive((l) => (l ? f(l) : l));

    askStream(
      q,
      mode,
      {
        onWebStatus: () => upd((l) => ({ ...l, webState: "searching" })),
        onMeta: (m) => {
          upd((l) => ({
            ...l,
            dialogId: m.dialog_id,
            rewrittenQuery: m.rewritten_query,
            tRewriteMs: m.t_rewrite_ms,
            cacheHit: m.cache_hit,
            cacheScore: m.cache_score,
          }));
        },
        onSources: (sources) => upd((l) => ({ ...l, sources })),
        onWebSources: (d) => upd((l) => ({ ...l, webSources: d.results, webState: d.status })),
        onToken: (t) => upd((l) => ({ ...l, waiting: false, streaming: true, answer: l.answer + t })),
        onDone: async (d) => {
          upd((l) => ({
            ...l,
            waiting: false,
            streaming: false,
            qaId: d.qa_id,
            dialogId: d.dialog_id,
            rewrittenQuery: d.rewritten_query,
            tRewriteMs: d.t_rewrite_ms,
            cacheHit: d.cache_hit,
            cacheScore: d.cache_score,
            noAnswer: d.no_answer,
            timing: {
              t_rewrite_ms: d.t_rewrite_ms,
              t_search_ms: d.t_search_ms,
              t_llm_ms: d.t_llm_ms,
              t_mcp_ms: d.t_mcp_ms,
              t_total_ms: d.t_total_ms,
            },
          }));
          qc.invalidateQueries({ queryKey: ["dialogs"] });
          qc.invalidateQueries({ queryKey: ["history"] });
          if (routeDialogId !== d.dialog_id) {
            nav(`/d/${d.dialog_id}`, { replace: true });
          }
          await qc.fetchQuery({
            queryKey: ["dialog", d.dialog_id],
            queryFn: () => api<DialogDetail>(`/api/dialogs/${d.dialog_id}`),
          });
          setLive(null);
          setSelectedTurnId(d.qa_id);
        },
        onError: (message) => {
          upd((l) => ({ ...l, waiting: false, streaming: false, error: message }));
          qc.invalidateQueries({ queryKey: ["dialogs"] });
          qc.invalidateQueries({ queryKey: ["health"] });
        },
      },
      ctrl.signal,
      targetDialogId,
    ).finally(() => {
      setLive((l) =>
        l && (l.waiting || l.streaming) ? { ...l, waiting: false, streaming: false, error: l.error ?? "Остановлено" } : l,
      );
      setTimeout(() => inputRef.current?.focus(), 0);
    });
  };

  const stop = () => {
    abortRef.current?.abort();
    qc.invalidateQueries({ queryKey: ["dialogs"] });
    if (currentDialogId != null) qc.invalidateQueries({ queryKey: ["dialog", currentDialogId] });
  };

  const rateTurn = async (qaId: number, stars: number) => {
    setRatingBusy(qaId);
    try {
      await post(`/api/qa/${qaId}/rating`, { stars });
      if (live && live.qaId === qaId) setLive((l) => (l ? { ...l, rating: stars } : l));
      if (currentDialogId != null) {
        qc.setQueryData<DialogDetail>(["dialog", currentDialogId], (d) =>
          d ? { ...d, turns: d.turns.map((t) => (t.id === qaId ? { ...t, rating: stars } : t)) } : d,
        );
      }
      qc.invalidateQueries({ queryKey: ["history"] });
    } finally {
      setRatingBusy(null);
    }
  };

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      send();
    }
  };

  const newDialog = () => {
    if (busy) return;
    setLive(null);
    setSelectedTurnId(null);
    setActiveCite(null);
    nav("/");
    setTimeout(() => inputRef.current?.focus(), 0);
  };

  const deleteDialog = async (id: number) => {
    await api(`/api/dialogs/${id}`, { method: "DELETE" });
    qc.invalidateQueries({ queryKey: ["dialogs"] });
    qc.removeQueries({ queryKey: ["dialog", id] });
    if (currentDialogId === id) {
      setLive(null);
      setSelectedTurnId(null);
      nav("/");
    }
  };

  const citeFrom = (turnKey: number | "live", label: string) => {
    setSelectedTurnId(turnKey);
    setCollapsed(false);
    setActiveCite(label);
    setPulse((p) => p + 1);
  };

  const hasContent = turns.length > 0 || live !== null;

  return (
    <div className="flex h-full">
      <DialogsColumn
        selectedDialogId={currentDialogId}
        busy={busy}
        onNew={newDialog}
        onDelete={deleteDialog}
      />

      <section className="flex min-w-0 flex-1 flex-col">
        <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto">
          <div className="mx-auto max-w-3xl space-y-8 px-6 py-8">
            {routeDialogId !== null && dialog.isLoading && !live && <div className="text-muted">Загрузка диалога…</div>}
            {routeDialogId !== null && dialog.isError && <div className="text-bad">Диалог не найден</div>}

            {turns.map((t, idx) => {
              const isSelected =
                selectedTurnId === t.id || (selectedTurnId === null && !live && idx === turns.length - 1);
              const turnLabels = new Set([
                ...(t.sources ?? []).map(lectureLabel),
                ...(t.mode === "web" ? t.web_sources ?? [] : []).map((w) => w.label),
              ]);
              return (
                <div
                  key={t.id}
                  onClick={() => setSelectedTurnId(t.id)}
                  className={`rounded-xl transition-colors ${
                    turns.length + (live ? 1 : 0) > 1
                      ? isSelected
                        ? "border border-accent/40 bg-panel/40 p-4"
                        : "cursor-pointer border border-transparent p-4 hover:border-line hover:bg-panel/20"
                      : ""
                  }`}
                >
                  <QaView
                    question={t.question}
                    rewrittenQuery={t.rewritten_query}
                    tRewriteMs={t.t_rewrite_ms}
                    cacheHit={t.cache_hit}
                    cacheScore={t.cache_score}
                    answer={t.answer}
                    createdAt={t.created_at}
                    error={t.status === "error" ? "Ответ не был получен из-за ошибки модели" : null}
                    noAnswer={t.no_answer}
                    labels={turnLabels}
                    mode={t.mode}
                    webState={(t.mode === "web" ? t.mcp_status : null) as WebState}
                    rating={t.rating}
                    onRate={(stars) => rateTurn(t.id, stars)}
                    ratingBusy={ratingBusy === t.id}
                    onCite={(lbl) => citeFrom(t.id, lbl)}
                    timing={{
                      t_rewrite_ms: t.t_rewrite_ms,
                      t_search_ms: t.t_search_ms,
                      t_llm_ms: t.t_llm_ms,
                      t_mcp_ms: t.t_mcp_ms,
                      t_total_ms: t.t_total_ms,
                    }}
                  />
                </div>
              );
            })}

            {live && (
              <div
                onClick={() => setSelectedTurnId("live")}
                className={`rounded-xl ${
                  turns.length > 0 ? "border border-accent/40 bg-panel/40 p-4" : ""
                }`}
              >
                <QaView
                  question={live.question}
                  rewrittenQuery={live.rewrittenQuery}
                  tRewriteMs={live.tRewriteMs}
                  cacheHit={live.cacheHit}
                  cacheScore={live.cacheScore}
                  answer={live.answer}
                  waiting={live.waiting}
                  streaming={live.streaming}
                  error={live.error}
                  noAnswer={live.noAnswer}
                  labels={
                    new Set([
                      ...live.sources.map(lectureLabel),
                      ...(live.webSources ?? []).map((w) => w.label),
                    ])
                  }
                  mode={live.mode}
                  webState={live.webState}
                  rating={live.rating}
                  onRate={live.qaId ? (stars) => rateTurn(live.qaId!, stars) : undefined}
                  ratingBusy={live.qaId !== null && ratingBusy === live.qaId}
                  onCite={(lbl) => citeFrom("live", lbl)}
                  timing={live.timing}
                />
              </div>
            )}

            {!hasContent && routeDialogId === null && legacyQaId === null && (
              <div className="mt-24 flex flex-col items-center text-center text-muted">
                <MessageSquareDashed size={40} className="mb-4 text-dim" />
                <div className="text-base text-fg">Начните диалог по лекциям курса</div>
                <div className="mt-1 max-w-md text-xs">
                  Задавайте уточняющие вопросы в рамках одного диалога — ассистент учтёт контекст предыдущих реплик. Для
                  новой темы нажмите «Новый диалог». Повторные вопросы в режиме «Только курс» ускоряются за счёт
                  семантического кэша.
                </div>
              </div>
            )}
          </div>
        </div>

        <div className="border-t border-line bg-bg px-6 py-4">
          <div className="mx-auto max-w-3xl">
            <div className="mb-2 flex items-center gap-2">
              <div className="flex rounded-md border border-line bg-panel p-0.5" role="radiogroup" aria-label="Режим ответа">
                {MODES.map((m) => (
                  <button
                    key={m.id}
                    role="radio"
                    aria-checked={mode === m.id}
                    title={m.hint}
                    disabled={busy}
                    onClick={() => setMode(m.id)}
                    className={`flex items-center gap-1.5 rounded px-2.5 py-1 text-xs disabled:opacity-50 ${
                      mode === m.id ? "bg-hover text-fg" : "text-muted hover:text-fg"
                    }`}
                  >
                    <m.icon size={13} /> {m.label}
                  </button>
                ))}
              </div>
              {mode === "web" && <span className="text-[11px] text-dim">во внешний поиск уходит только текст вопроса</span>}
              {currentDialogId != null && (
                <span className="ml-auto text-[11px] text-dim">уточняющие вопросы учитывают контекст диалога</span>
              )}
            </div>
            <div className="flex items-end gap-2 rounded-xl border border-line bg-panel2 p-2 focus-within:border-accent">
              <textarea
                ref={inputRef}
                rows={Math.min(6, Math.max(1, input.split("\n").length))}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={onKey}
                placeholder={
                  notReadyText ||
                  (currentDialogId != null
                    ? "Задайте уточняющий вопрос в этом диалоге…"
                    : "Спросите что-нибудь по лекциям…")
                }
                className="max-h-40 min-h-[36px] flex-1 resize-none bg-transparent px-2 py-1.5 text-[15px] outline-none placeholder:text-dim"
                autoFocus
              />
              {busy ? (
                <button onClick={stop} title="Остановить" className="grid h-9 w-9 place-items-center rounded-lg bg-hover text-fg hover:bg-line">
                  <Square size={14} className="fill-current" />
                </button>
              ) : (
                <button
                  onClick={send}
                  title="Отправить"
                  disabled={!input.trim() || input.length > MAX_LEN || notReady}
                  className="grid h-9 w-9 place-items-center rounded-lg bg-accent text-white hover:bg-violet-500 disabled:opacity-30"
                >
                  <ArrowUp size={18} />
                </button>
              )}
            </div>
            <div className="mt-1.5 flex justify-between gap-2 font-mono text-[11px] text-dim">
              <span>Enter — отправить · Shift+Enter — новая строка</span>
              <span className={input.length > MAX_LEN ? "text-bad" : ""}>
                {input.length}/{MAX_LEN}
              </span>
            </div>
          </div>
        </div>
      </section>

      <SourcesPanel
        sources={panelTurn?.sources ?? []}
        webSources={panelTurn?.webSources ?? null}
        webState={panelTurn?.webState ?? null}
        cited={panelCited}
        active={activeCite}
        pulse={pulse}
        collapsed={collapsed}
        onCollapse={setCollapsed}
        loading={!!panelTurn?.waiting}
      />
    </div>
  );
}

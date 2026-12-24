import { type FormEvent, type KeyboardEvent, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client";
import type { AskResponse, Conversation, RunDetail } from "../api/types";
import { AnswerView } from "../components/AnswerView";
import { useApp } from "../components/AppContext";
import { ErrorBox, NeedsDataset } from "../components/Status";
import { Empty, PageHeader } from "../components/ui";
import { errorText, useAsync } from "../components/useAsync";

interface Turn {
  question: string;
  result: AskResponse;
  latencyMs: number | null;
}

const OLIST_EXAMPLES = [
  "Why did revenue decrease last month?",
  "Show revenue by region for 2017.",
  "Top 5 product categories by units sold in 2018",
  "What was the cancellation rate in 2017?",
];
const SALES_EXAMPLES = [
  "Why did revenue change last month?",
  "Show revenue by category for last month.",
  "Top 5 products by revenue last month",
  "What was the average order value last month?",
];
const HISTORY_PAGE = 100;
const HISTORY_SHOWN = 30;

/** Every conversation on the dataset; the API returns at most 100 at a time. */
async function loadConversations(datasetId: number): Promise<Conversation[]> {
  const first = await api.conversations(datasetId, HISTORY_PAGE, 0);
  const offsets: number[] = [];
  for (let at = HISTORY_PAGE; at < first.total; at += HISTORY_PAGE) offsets.push(at);
  const rest = await Promise.all(offsets.map((at) => api.conversations(datasetId, HISTORY_PAGE, at)));
  return [first, ...rest].flatMap((p) => p.items);
}

/** The run ids written by the benchmark, so its questions can be kept out of the history. */
async function loadBenchmarkRunIds(): Promise<Set<string>> {
  const runs = await api.evalRuns();
  const details = await Promise.all(runs.items.map((r) => api.evalRun(r.eval_run_id)));
  return new Set(details.flatMap((d) => d.results.map((q) => String(q.details.run_id))));
}

function dayLabel(iso: string): string {
  const day = new Date(iso).toDateString();
  if (day === new Date().toDateString()) return "Today";
  if (day === new Date(Date.now() - 86_400_000).toDateString()) return "Yesterday";
  return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

function History({ items, benchmarkIds, activeId, onOpen }: {
  items: Conversation[]; benchmarkIds: Set<string>; activeId: string | null; onOpen: (id: string) => void;
}) {
  const [showBenchmark, setShowBenchmark] = useState(false);
  const [limit, setLimit] = useState(HISTORY_SHOWN);
  const visible = items.filter((c) => showBenchmark || !c.runs.some((r) => benchmarkIds.has(r.run_id)));
  const days = new Map<string, Conversation[]>();
  for (const c of visible.slice(0, limit)) {
    const label = dayLabel(c.last_at);
    days.set(label, [...(days.get(label) ?? []), c]);
  }
  return (
    <>
      {visible.length === 0 && <p className="muted small">No questions yet.</p>}
      {[...days.entries()].map(([label, group]) => (
        <div key={label}>
          <h3>{label}</h3>
          <ul>
            {group.map((c) => (
              <li key={c.conversation_id}>
                <button type="button" className={`link ${c.conversation_id === activeId ? "active" : ""}`}
                        title={`${c.runs[0]?.question ?? ""} (${c.runs.length} question(s))`}
                        onClick={() => onOpen(c.conversation_id)}>
                  <span>{c.runs[0]?.question ?? "(no question)"}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      ))}
      {visible.length > limit && (
        <button type="button" className="link small" onClick={() => setLimit(limit + HISTORY_SHOWN)}>Show more</button>
      )}
      {benchmarkIds.size > 0 && (
        <p>
          <label className="check">
            <input type="checkbox" checked={showBenchmark} onChange={(e) => setShowBenchmark(e.target.checked)} />
            Show benchmark questions
          </label>
        </p>
      )}
    </>
  );
}

/** A stored run, shaped like an /ask response so the same view renders it. */
function fromRun(run: RunDetail): AskResponse {
  const stored = run.answer;
  return {
    run_id: run.run_id,
    conversation_id: run.conversation_id ?? "",
    status: run.status,
    route: run.route ?? undefined,
    answer: stored?.answer ?? { summary: run.error ?? "No answer was stored.", findings: [], caveats: [] },
    verification: run.verification,
    evidence: stored?.evidence ?? [],
    queries: run.queries,
  };
}

function useElapsed(running: boolean): number {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    if (!running) return;
    setSeconds(0);
    const timer = setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => clearInterval(timer);
  }, [running]);
  return seconds;
}

export function Analyst() {
  const { datasets, datasetId } = useApp();
  const isSalesFile = datasets.find((d) => d.dataset_id === datasetId)?.source_profile === "sales_v1";
  const examples = isSalesFile ? SALES_EXAMPLES : OLIST_EXAMPLES;
  const conversations = useAsync(() => (datasetId ? loadConversations(datasetId) : null), [datasetId]);
  const benchmark = useAsync(loadBenchmarkRunIds, []);
  const benchmarkIds = useMemo(() => benchmark.data ?? new Set<string>(), [benchmark.data]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const elapsed = useElapsed(running);
  const target = useRef<HTMLDivElement>(null);
  const [targetIndex, setTargetIndex] = useState(0);

  // A new answer scrolls into view; an opened conversation starts at its first question.
  useEffect(() => {
    if (turns.length) target.current?.scrollIntoView?.({ block: "start" });
  }, [turns]);

  useEffect(() => {
    setConversationId(null);
    setTurns([]);
  }, [datasetId]);

  async function openConversation(id: string) {
    const conversation = conversations.data?.find((c) => c.conversation_id === id);
    if (!conversation) return;
    setError(null);
    setConversationId(id);
    try {
      const runs = await Promise.all(conversation.runs.map((r) => api.run(r.run_id)));
      setTargetIndex(0);
      setTurns(runs.map((run) => ({ question: run.question ?? "", result: fromRun(run), latencyMs: run.latency_ms })));
    } catch (err) {
      setError(errorText(err));
    }
  }

  async function ask(event: FormEvent) {
    event.preventDefault();
    const text = question.trim();
    if (!datasetId || !text) return;
    setRunning(true);
    setError(null);
    const started = performance.now();
    try {
      const result = await api.ask(datasetId, text, conversationId);
      setConversationId(result.conversation_id);
      setTargetIndex(turns.length);
      setTurns((prev) => [...prev, { question: text, result, latencyMs: performance.now() - started }]);
      setQuestion("");
      conversations.reload();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setRunning(false);
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      if (!running) event.currentTarget.form?.requestSubmit();
    }
  }

  if (!datasetId) return <NeedsDataset />;
  return (
    <section className="stack">
      <PageHeader title="AI Analyst" description="Ask a business question about the selected dataset.">
        <button type="button" className="secondary" disabled={running}
                onClick={() => { setConversationId(null); setTurns([]); setError(null); }}>
          New conversation
        </button>
      </PageHeader>
      <div className="analyst">
        <div className="stack">
          {turns.length === 0 && !running && (
            <Empty title="What would you like to know?">
              Each answer shows the figures behind it and the SQL that produced them.
              <div className="suggestions">
                {examples.map((q) => (
                  <button key={q} type="button" className="secondary small" onClick={() => setQuestion(q)}>{q}</button>
                ))}
              </div>
            </Empty>
          )}
          {turns.map((t, i) => (
            <div key={t.result.run_id} ref={i === targetIndex ? target : undefined} className="answer">
              <AnswerView result={t.result} question={t.question} latencyMs={t.latencyMs} />
            </div>
          ))}
          {running && (
            <p className="card card-body" role="status">
              <strong>Analysing…</strong> <span className="muted">{elapsed} s. Reading the question, querying the
              data, writing the answer and checking its figures. This usually takes 5 to 20 seconds.</span>
            </p>
          )}
          <ErrorBox message={error} />
          <form onSubmit={ask} className="ask">
            <textarea value={question} onChange={(e) => setQuestion(e.target.value)} onKeyDown={onKeyDown} rows={1}
                      aria-label="Question" placeholder="Ask about your data" maxLength={1000} />
            <button type="submit" disabled={running || !question.trim()}>Ask</button>
          </form>
        </div>
        <aside className="card card-body history">
          <h2>History</h2>
          <ErrorBox message={conversations.error} />
          {/* Wait for the benchmark ids, so its questions never flash up and disappear. */}
          {conversations.data && !benchmark.loading && (
            <History items={conversations.data} benchmarkIds={benchmarkIds} activeId={conversationId}
                     onOpen={(id) => void openConversation(id)} />
          )}
        </aside>
      </div>
    </section>
  );
}

import { useEffect, useRef, useState } from "react";
import type { Board, Card, CardState, Column, Create } from "../shared/board.ts";
import { ChangeList, DiffDialog } from "./Changes.tsx";
import { DecisionForm, NewCard, SentStatus, TodoForm } from "./Decision.tsx";

const REFRESH_MS = 2000;

type OpenDiff = (branch: string, path: string) => void;

/** What a card needs from the board around it. */
interface CardContext {
  now: number;
  openDiff: OpenDiff;
  /** the factory applies the decisions taken on the board */
  decide: boolean;
  /** reads the board again, now */
  refresh: () => void;
  /** the product is on GitHub, where the issues are */
  github: boolean;
}

export function App() {
  const [board, setBoard] = useState<Board>();
  const [offline, setOffline] = useState(false);
  const [diff, setDiff] = useState<{ branch: string; path: string }>();
  const openDiff: OpenDiff = (branch, path) => setDiff({ branch, path });
  const refreshNow = useRef(() => {});

  useEffect(() => {
    let closed = false;
    let timer: number | undefined;
    let busy = false;
    let again = false;
    const refresh = async () => {
      if (busy) {
        again = true;
        return;
      }
      busy = true;
      window.clearTimeout(timer);
      try {
        const response = await fetch("/api/board");
        if (!response.ok) throw new Error(response.statusText);
        const next = (await response.json()) as Board;
        if (!closed) {
          setBoard(next);
          setOffline(false);
        }
      } catch {
        if (!closed) setOffline(true);
      }
      busy = false;
      if (closed) return;
      if (again) {
        again = false;
        void refresh();
      } else {
        timer = window.setTimeout(refresh, REFRESH_MS);
      }
    };
    refreshNow.current = () => void refresh();
    void refresh();
    return () => {
      closed = true;
      window.clearTimeout(timer);
    };
  }, []);

  const product = board?.product;
  useEffect(() => {
    if (product) document.title = `${product} · SoftwareFactory`;
  }, [product]);

  const context: CardContext = {
    now: Date.now(),
    openDiff,
    decide: board?.decide ?? false,
    refresh: () => refreshNow.current(),
    github: board?.create?.available ?? false,
  };
  return (
    <div className="app">
      <header className="top">
        <div>
          <p className="eyebrow">SoftwareFactory</p>
          <h1>{product ?? "…"}</h1>
        </div>
        <p className={`live ${offline ? "offline" : board ? "on" : ""}`} role="status">
          {offline ? "Dashboard server unreachable, retrying…" : board ? "Live" : "Loading…"}
        </p>
      </header>
      {board && (
        <main className="board">
          {board.columns.map((column) => (
            <ColumnView
              key={column.id}
              column={column}
              create={column.id === "todo" && board.create?.available ? board.create : undefined}
              context={context}
            />
          ))}
        </main>
      )}
      {diff && <DiffDialog key={`${diff.branch}/${diff.path}`} {...diff} onClose={() => setDiff(undefined)} />}
    </div>
  );
}

function ColumnView({ column, create, context }: { column: Column; create?: Create; context: CardContext }) {
  const heading = `column-${column.id}`;
  return (
    <section className={`column ${column.id}`} aria-labelledby={heading}>
      <h2 id={heading}>
        <span className="title">{column.title}</span>
        {column.hint && <span className="hint">{column.hint}</span>}
        <span className="count">{column.cards.length}</span>
      </h2>
      <div className="cards">
        {create && <NewCard create={create} decide={context.decide} onSent={context.refresh} />}
        {column.cards.length ? (
          column.cards.map((card) => (
            <CardView key={card.id} card={card} column={column.id} context={context} />
          ))
        ) : (
          !create && <p className="empty">Nothing here</p>
        )}
      </div>
    </section>
  );
}

function CardView({ card, column, context }: { card: Card; column: Column["id"]; context: CardContext }) {
  const { branch, changes } = card;
  const { now, openDiff } = context;
  const merged = column === "done";
  return (
    <article className={`card ${card.state}`}>
      <div className="card-top">
        {!card.draft && <span className="id">{card.id}</span>}
        <span className={`tag reason ${column}`} title="Why it is in this column">
          {card.reason}
        </span>
        {card.update && card.reason !== "update" && <span className="tag">update</span>}
        {card.kind && <span className="tag">{card.kind}</span>}
      </div>
      <h3>{card.title}</h3>
      <p className="activity">
        <StateIcon state={card.state} merged={merged} />
        <span>
          {card.activity}
          {card.since && (
            <time dateTime={card.since} title={new Date(card.since).toLocaleString()}>
              {" · "}
              {elapsed(card.since, now)}
              {card.state === "stopped" && " ago"}
            </time>
          )}
        </span>
      </p>
      {(card.branch || card.attempt || card.issue || card.pullRequest || card.report) && (
        <p className="meta">
          {card.branch && <code>{card.branch}</code>}
          {card.attempt && <span>attempt {card.attempt}</span>}
          {card.issue && (
            <a href={card.issue} target="_blank" rel="noreferrer">
              issue
            </a>
          )}
          {card.pullRequest && (
            <a href={card.pullRequest} target="_blank" rel="noreferrer">
              pull request
            </a>
          )}
          {card.report && (
            <a href={`/reports/${encodeURIComponent(card.report)}`} target="_blank" rel="noreferrer">
              last report
            </a>
          )}
        </p>
      )}
      {branch && changes && <ChangeList changes={changes} onOpen={(path) => openDiff(branch, path)} />}
      {branch && column === "approval" && (card.state === "waiting" || card.decision) && (
        <DecisionForm
          key={branch}
          branch={branch}
          decide={context.decide}
          decision={card.decision}
          refused={card.refused}
          onSent={context.refresh}
        />
      )}
      {card.draft && card.decision && <SentStatus decision={card.decision} decide={context.decide} />}
      {card.startIssue !== undefined && (column === "todo" || card.decision?.decision === "edit") && (
        <TodoForm
          key={card.startIssue}
          issue={card.startIssue}
          decide={context.decide}
          decision={card.decision}
          refused={card.refused}
          onSent={context.refresh}
        />
      )}
      {card.editIssue !== undefined && context.github && (column === "done" || card.decision?.decision === "edit") && (
        <TodoForm
          key={card.editIssue}
          issue={card.editIssue}
          merged
          decide={context.decide}
          decision={card.decision}
          refused={card.refused}
          onSent={context.refresh}
        />
      )}
      {card.description && (
        <details>
          <summary>Description</summary>
          <p className="description">{card.description}</p>
        </details>
      )}
    </article>
  );
}

/** Always next to the activity it stands for: the color never carries the state alone. */
function StateIcon({ state, merged }: { state: CardState; merged: boolean }) {
  if (state === "running") return <span className="icon pulse" aria-hidden="true" />;
  const look = state === "idle" && merged ? "merged" : state;
  return (
    <svg className={`icon ${look}`} viewBox="0 0 16 16" aria-hidden="true">
      <circle cx="8" cy="8" r="7" />
      {look === "waiting" && <path d="M6.25 5v6M9.75 5v6" />}
      {look === "stopped" && <path d="M5.5 5.5l5 5M10.5 5.5l-5 5" />}
      {look === "merged" && <path d="M4.75 8.25l2.25 2.25 4.25-4.5" />}
    </svg>
  );
}

function elapsed(since: string, now: number): string {
  const seconds = Math.max(0, Math.floor((now - Date.parse(since)) / 1000));
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ${String(minutes % 60).padStart(2, "0")}`;
  return `${Math.floor(hours / 24)} d`;
}

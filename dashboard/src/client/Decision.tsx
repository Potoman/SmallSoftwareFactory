import { useEffect, useId, useState, type KeyboardEvent } from "react";
import type {
  CardDecision,
  CommentRequest,
  DecisionKind,
  Create,
  DecisionRequest,
  NewRequest,
  StartRequest,
} from "../shared/board.ts";

const SENT: Record<DecisionKind, Record<CardDecision["state"], string>> = {
  start: {
    pending: "Started. The factory takes it in a moment…",
    applying: "The factory writes the requirement from the issue, then runs the chain on it.",
  },
  new: {
    pending: "Sent. The factory takes it in a moment…",
    applying: "The issue-editor writes the issue from your need, then it is created on GitHub and comes in Todo.",
  },
  edit: {
    pending: "Comment sent. The factory takes it in a moment…",
    applying: "The issue is rewritten from your comment. The card comes back to Todo once it is done.",
  },
  approve: {
    pending: "Approved. The factory takes your decision in a moment…",
    applying: "Approved. The factory applies your decision: merge, then regression tests.",
  },
  reject: {
    pending: "Sent back with your remarks. The factory takes them in a moment…",
    applying: "Sent back. The implementer takes your remarks, then the branch is tested again.",
  },
};

const NO_RUNNER =
  "The factory does not take decisions from the board right now: start the dashboard again with /sf:dashboard.";

/** Posts a decision; the error the server answered with, if it refused it. */
async function post(
  path: string,
  request: DecisionRequest | StartRequest | CommentRequest | NewRequest,
): Promise<void> {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (!response.ok) throw new Error(await response.text());
}

function failureText(failure: unknown): string {
  return failure instanceof Error && failure.message ? failure.message : "The dashboard server does not answer.";
}

/** What the factory does with a decision taken on the board, on the card it is about. */
export function SentStatus({ decision, decide }: { decision: CardDecision; decide: boolean }) {
  return (
    <div className={`decision sent ${decision.decision}`} role="status">
      <p>{SENT[decision.decision][decision.state]}</p>
      {!decide && decision.state === "pending" && <p className="decision-hint">{NO_RUNNER}</p>}
    </div>
  );
}

/** The empty card on top of the Todo column: a need written there becomes an issue, as "factory.sh new"
 * would. Meanwhile, it is a card of the In review column, tagged writing. */
export function NewCard({ create, decide, onSent }: { create: Create; decide: boolean; onSent: () => void }) {
  const field = useId();
  const [need, setNeed] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string>();

  // a need the factory refused comes back here, to fix it, unless you write another one already
  useEffect(() => {
    if (create.text) setNeed((current) => current || create.text || "");
  }, [create.text, create.refused]);

  const hasNeed = need.trim() !== "";
  const send = async () => {
    if (!hasNeed || sending || !decide) return;
    setSending(true);
    setError(undefined);
    try {
      await post("/api/new", { need });
      setNeed("");
      onSent();
    } catch (failure) {
      setError(failureText(failure));
    } finally {
      setSending(false);
    }
  };
  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      void send();
    }
  };

  return (
    <article className="card new-card">
      <div className="card-top">
        <span className="tag reason todo">new requirement</span>
      </div>
      <div className="decision">
        {create.refused && (
          <p className="decision-error" role="alert">
            No issue created: {create.refused}
          </p>
        )}
        <label htmlFor={field}>What the product should do</label>
        <textarea
          id={field}
          rows={3}
          value={need}
          disabled={!decide || sending}
          placeholder="An issue is written from it on GitHub, then comes in Todo"
          onChange={(event) => setNeed(event.target.value)}
          onKeyDown={onKeyDown}
        />
        <div className="decision-buttons">
          <button
            type="button"
            className="primary"
            disabled={!decide || sending || !hasNeed}
            onClick={() => void send()}
          >
            Create
          </button>
        </div>
        {error && (
          <p className="decision-error" role="alert">
            {error}
          </p>
        )}
        {!decide && <p className="decision-hint">{NO_RUNNER}</p>}
      </div>
    </article>
  );
}

type TodoKind = "start" | "edit";

const REOPENED: Record<CardDecision["state"], string> = {
  pending: "Sent. The factory takes your change in a moment…",
  applying: "The issue is rewritten from your change and reopened: it then waits in Todo for a start.",
};

/** A card of the Todo column: start the chain on its issue, as "factory.sh start" would (the factory writes
 * its requirement, then checks, implements and tests it, up to your approval), or comment it, as "factory.sh
 * edit" would: the issue is rewritten from your comment, then comes back to Todo. On a card of the Done column
 * (merged), only Edit: the issue is rewritten from your change, then reopened in Todo, to update its
 * requirement once started. */
export function TodoForm({
  issue,
  merged = false,
  decide,
  decision,
  refused,
  onSent,
}: {
  issue: number;
  merged?: boolean;
  /** the factory applies the decisions taken on the board */
  decide: boolean;
  decision?: CardDecision;
  refused?: string;
  onSent: () => void;
}) {
  const field = useId();
  const [commenting, setCommenting] = useState(false);
  const [comment, setComment] = useState("");
  const [sending, setSending] = useState(false);
  // shown until the board has the request
  const [sent, setSent] = useState<TodoKind>();
  const [error, setError] = useState<string>();

  useEffect(() => {
    if (decision || refused) setSent(undefined);
  }, [decision, refused]);

  const shown = decision ?? (sent && { decision: sent, state: "pending" as const });
  if (shown) {
    return (
      <div className={`decision sent ${shown.decision}`} role="status">
        <p>{merged && shown.decision === "edit" ? REOPENED[shown.state] : SENT[shown.decision][shown.state]}</p>
        {!decide && shown.state === "pending" && <p className="decision-hint">{NO_RUNNER}</p>}
      </div>
    );
  }

  const send = async (kind: TodoKind) => {
    setSending(true);
    setError(undefined);
    try {
      if (kind === "start") await post("/api/start", { issue });
      else await post("/api/comment", { issue, comment });
      setSent(kind);
      setComment("");
      setCommenting(false);
      onSent();
    } catch (failure) {
      setError(failureText(failure));
    } finally {
      setSending(false);
    }
  };

  const hasComment = comment.trim() !== "";
  const sendComment = () => hasComment && !sending && decide && void send("edit");
  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      sendComment();
    }
  };

  return (
    <div className="decision">
      {refused && (
        <p className="decision-error" role="alert">
          The factory refused your last request: {refused}
        </p>
      )}
      {commenting ? (
        <>
          <label htmlFor={field}>{merged ? "What to change in the requirement" : "What to change in the issue"}</label>
          <textarea
            id={field}
            rows={3}
            autoFocus
            value={comment}
            disabled={!decide || sending}
            placeholder={
              merged
                ? "Its issue is rewritten from your change and reopened, then waits in Todo for a start"
                : "The issue is rewritten from your comment, then comes back here"
            }
            onChange={(event) => setComment(event.target.value)}
            onKeyDown={onKeyDown}
          />
          <div className="decision-buttons">
            <button
              type="button"
              className="primary"
              disabled={!decide || sending || !hasComment}
              onClick={sendComment}
            >
              {merged ? "Send change" : "Send comment"}
            </button>
            <button type="button" disabled={sending} onClick={() => setCommenting(false)}>
              Cancel
            </button>
          </div>
        </>
      ) : (
        <div className="decision-buttons">
          {!merged && (
            <button type="button" className="primary" disabled={!decide || sending} onClick={() => void send("start")}>
              Start
            </button>
          )}
          <button type="button" disabled={!decide || sending} onClick={() => setCommenting(true)}>
            {merged ? "Edit" : "Comment"}
          </button>
        </div>
      )}
      {error && (
        <p className="decision-error" role="alert">
          {error}
        </p>
      )}
      {!decide && <p className="decision-hint">{NO_RUNNER}</p>}
    </div>
  );
}

/** Your decision on a branch waiting for your approval: approve it, or send it back to the implementer
 * with your remarks. The factory applies it as "factory.sh approve" or "reject" would. */
export function DecisionForm({
  branch,
  decide,
  decision,
  refused,
  onSent,
}: {
  branch: string;
  /** the factory applies the decisions taken on the board */
  decide: boolean;
  decision?: CardDecision;
  refused?: string;
  onSent: () => void;
}) {
  const field = useId();
  const [remarks, setRemarks] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [sending, setSending] = useState(false);
  // shown until the board has the decision
  const [sent, setSent] = useState<DecisionRequest["decision"]>();
  const [error, setError] = useState<string>();

  useEffect(() => {
    if (decision || refused) setSent(undefined);
  }, [decision, refused]);

  const shown = decision ?? (sent && { decision: sent, state: "pending" as const });
  if (shown) {
    return (
      <div className={`decision sent ${shown.decision}`} role="status">
        <p>{SENT[shown.decision][shown.state]}</p>
        {!decide && shown.state === "pending" && <p className="decision-hint">{NO_RUNNER}</p>}
      </div>
    );
  }

  const send = async (kind: DecisionRequest["decision"]) => {
    setSending(true);
    setError(undefined);
    try {
      await post("/api/decision", { branch, decision: kind, comment: kind === "reject" ? remarks : "" });
      setSent(kind);
      setRemarks("");
      setConfirming(false);
      onSent();
    } catch (failure) {
      setError(failureText(failure));
    } finally {
      setSending(false);
    }
  };

  const hasRemarks = remarks.trim() !== "";
  const sendBack = () => hasRemarks && !sending && decide && void send("reject");
  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      sendBack();
    }
  };

  return (
    <div className="decision">
      {refused && (
        <p className="decision-error" role="alert">
          The factory refused your last decision: {refused}
        </p>
      )}
      <label htmlFor={field}>Your remarks for the implementer</label>
      <textarea
        id={field}
        rows={3}
        value={remarks}
        disabled={!decide || sending}
        placeholder="What to change before you approve it"
        onChange={(event) => setRemarks(event.target.value)}
        onKeyDown={onKeyDown}
      />
      {confirming ? (
        <div className="decision-confirm">
          <p>
            Merge <code>{branch}</code> into master?
            {hasRemarks && " Your remarks will not be sent."}
          </p>
          <div className="decision-buttons">
            <button type="button" className="primary approve" disabled={sending} onClick={() => void send("approve")}>
              Merge
            </button>
            <button type="button" disabled={sending} onClick={() => setConfirming(false)}>
              Cancel
            </button>
          </div>
        </div>
      ) : (
        <div className="decision-buttons">
          <button
            type="button"
            className="primary"
            disabled={!decide || sending || !hasRemarks}
            title={hasRemarks ? "Ctrl+Enter" : "Write your remarks first"}
            onClick={sendBack}
          >
            Send back with remarks
          </button>
          <button type="button" className="approve" disabled={!decide || sending} onClick={() => setConfirming(true)}>
            Approve
          </button>
        </div>
      )}
      {error && (
        <p className="decision-error" role="alert">
          {error}
        </p>
      )}
      {!decide && <p className="decision-hint">{NO_RUNNER}</p>}
    </div>
  );
}

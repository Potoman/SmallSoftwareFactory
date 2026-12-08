import { useEffect, useId, useState, type KeyboardEvent } from "react";
import type { CardDecision, DecisionKind, DecisionRequest } from "../shared/board.ts";

const SENT: Record<DecisionKind, Record<CardDecision["state"], string>> = {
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
  const [sent, setSent] = useState<DecisionKind>();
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

  const send = async (kind: DecisionKind) => {
    setSending(true);
    setError(undefined);
    try {
      const request: DecisionRequest = { branch, decision: kind, comment: kind === "reject" ? remarks : "" };
      const response = await fetch("/api/decision", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(request),
      });
      if (!response.ok) throw new Error(await response.text());
      setSent(kind);
      setRemarks("");
      setConfirming(false);
      onSent();
    } catch (failure) {
      setError(failure instanceof Error && failure.message ? failure.message : "The dashboard server does not answer.");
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

// The board the server (scripts/softwarefactory/board_view.py) builds and the page shows.

export type ColumnId = "todo" | "progress" | "review" | "approval" | "done";

/** running: an agent works on it. waiting: for your approval. stopped: its pipeline failed, or was
 * killed. idle: nothing runs on it. */
export type CardState = "running" | "waiting" | "stopped" | "idle";

export interface Card {
  /** REQ-012, or #12 for an issue of GitHub that no pipeline was started on, or new-1 for an issue being
   * created from the board */
  id: string;
  /** an issue being created from the board: it has no number yet */
  draft?: boolean;
  /** why it is in its column, in a word or two: "new", "writing", "fix: failed test", "after merge"… */
  reason: string;
  title: string;
  description: string;
  kind?: string;
  /** a change to a merged requirement */
  update: boolean;
  branch?: string;
  /** what happens to it, in a few words */
  activity: string;
  state: CardState;
  /** when the activity began (ISO 8601) */
  since?: string;
  /** candidate tests used so far, "2/3" */
  attempt?: string;
  /** file name of its last report */
  report?: string;
  /** the URL of its issue, for an issue that no pipeline was started on */
  issue?: string;
  /** the URL of its pull request, when the product is on GitHub */
  pullRequest?: string;
  /** what its branch changes, while it waits for your approval */
  changes?: Changes;
  /** the decision you took on the board for its branch, or its start, until it is applied */
  decision?: CardDecision;
  /** why the factory refused the last decision you took on it: while it still waits for your approval, or
   * for a start, while it is still in the Todo column */
  refused?: string;
  /** in the Todo column, the number of its open issue: the board can start the chain on it, or rewrite it
   * from a comment */
  startIssue?: number;
  /** in the Done column, the number of its closed issue: the board can rewrite it from a comment, then
   * reopen it to update the requirement */
  editIssue?: number;
}

/** approve, reject: a branch waiting for your approval. start, edit: a card of the Todo column. new: an
 * issue created from the board. */
export type DecisionKind = "approve" | "reject" | "start" | "edit" | "new";

export interface CardDecision {
  decision: DecisionKind;
  /** pending: the factory has not taken it yet. applying: its pipeline runs. */
  state: "pending" | "applying";
}

/** What the page posts to /api/start: start the chain on an issue, as "factory.sh start" would. */
export interface StartRequest {
  issue: number;
}

/** What the page posts to /api/comment: rewrite an issue from a comment, as "factory.sh edit" would. */
export interface CommentRequest {
  issue: number;
  comment: string;
}

/** What the page posts to /api/new: create an issue from a need, as "factory.sh new" would. */
export interface NewRequest {
  need: string;
}

/** The empty card on top of the Todo column. */
export interface Create {
  /** the product is on GitHub, where the issues are */
  available: boolean;
  /** why the factory refused the last need written there, and that need */
  refused?: string;
  text?: string;
}

/** What the page posts to /api/decision. */
export interface DecisionRequest {
  branch: string;
  decision: "approve" | "reject";
  /** what the implementer has to change: required to reject */
  comment: string;
}

export interface FileChange {
  path: string;
  /** the former path of a renamed or copied file */
  from?: string;
  status: "added" | "modified" | "deleted" | "renamed" | "copied" | "type changed";
  /** lines added and removed, none for a binary file */
  added?: number;
  removed?: number;
}

export interface Changes {
  files: FileChange[];
  added: number;
  removed: number;
}

/** A file of `git diff master...<branch>`, with its patch. */
export interface FileDiff extends FileChange {
  patch: string;
}

export interface Column {
  id: ColumnId;
  title: string;
  hint?: string;
  cards: Card[];
}

export interface Board {
  product: string;
  columns: Column[];
  /** the factory applies the decisions taken on the board: its server does */
  decide: boolean;
  create?: Create;
}

// The board the server builds and the page shows.

export type ColumnId = "todo" | "progress" | "review" | "approval" | "done";

/** running: an agent works on it. waiting: for your approval. stopped: its pipeline failed, or was
 * killed. idle: nothing runs on it. */
export type CardState = "running" | "waiting" | "stopped" | "idle";

export interface Card {
  id: string;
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
  /** what its branch changes, while it waits for your approval */
  changes?: Changes;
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
}

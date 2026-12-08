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

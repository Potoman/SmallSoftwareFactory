import { link, readdir, readFile, unlink, writeFile } from "node:fs/promises";
import { join } from "node:path";
import type { DecisionKind } from "../shared/board.ts";

/** A runner silent for longer is dead (RUNNER_TIMEOUT_SECONDS in scripts/softwarefactory/dashboard.py). */
const RUNNER_TIMEOUT_MS = 10_000;
const BRANCH_FILE = /^(REQ-\d{3,}-[a-z0-9-]+)\.(json|applying|error)$/;

export interface Taken {
  decision: DecisionKind;
  /** pending: the factory has not taken it yet. applying: its pipeline runs. */
  state: "pending" | "applying";
}

export interface Refusal {
  /** ISO 8601 */
  at: string;
  message: string;
}

export interface DecisionsState {
  /** a decision runner of the host is alive: decisions taken on the board are applied */
  runner: boolean;
  taken: Map<string, Taken>;
  refused: Map<string, Refusal>;
}

/** The decisions taken on the board, by branch, in <state>/decisions: the only folder the dashboard
 * writes in. The decision runner of the host (scripts/softwarefactory/dashboard.py) applies them as
 * "factory.sh approve|reject" would: <branch>.json waits for it, <branch>.applying is being applied,
 * <branch>.error says why the orchestrator refused it, .runner-<pid> is its heartbeat. */
export class Decisions {
  private readonly dir: string;

  constructor(dir: string) {
    this.dir = dir;
  }

  async read(now: number): Promise<DecisionsState> {
    const state: DecisionsState = { runner: false, taken: new Map(), refused: new Map() };
    for (const name of await readdir(this.dir).catch(() => [] as string[])) {
      try {
        if (name.startsWith(".runner-")) {
          const { beat } = JSON.parse(await readFile(join(this.dir, name), "utf8")) as { beat: string };
          state.runner ||= now - Date.parse(beat) < RUNNER_TIMEOUT_MS;
          continue;
        }
        const match = BRANCH_FILE.exec(name);
        if (!match) continue;
        const [, branch, suffix] = match;
        const content = JSON.parse(await readFile(join(this.dir, name), "utf8"));
        if (suffix === "error") {
          state.refused.set(branch, content as Refusal);
        } else if (content.decision === "approve" || content.decision === "reject") {
          state.taken.set(branch, { decision: content.decision, state: suffix === "json" ? "pending" : "applying" });
        }
      } catch {
        // being written, renamed or removed
      }
    }
    return state;
  }

  /** Records a decision for the runner. Fails if one is recorded for the branch already. */
  async record(branch: string, decision: DecisionKind, comment: string): Promise<void> {
    const file = join(this.dir, `${branch}.json`);
    const partial = join(this.dir, `.${branch}.${process.pid}.${Date.now()}.partial`);
    await writeFile(partial, JSON.stringify({ decision, comment, at: new Date().toISOString() }), { flag: "wx" });
    try {
      await unlink(join(this.dir, `${branch}.error`)).catch(() => undefined);
      // whole or absent for the runner; and fails, unlike a rename, if a decision is there already
      await link(partial, file);
    } finally {
      await unlink(partial);
    }
  }
}

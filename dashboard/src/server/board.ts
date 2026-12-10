import { readdir, readFile } from "node:fs/promises";
import { join } from "node:path";
import type { Board, Card, CardState, Column, ColumnId, DecisionKind, FileDiff } from "../shared/board.ts";
import { Decisions } from "./decisions.ts";
import { changes, diff } from "./diff.ts";
import { git, gitOrEmpty } from "./git.ts";

type Stage = "check" | "implement" | "test" | "validate" | "fix" | "merge" | "regression";

/** Where the pipeline of a requirement stands: the file the orchestrator writes for it in
 * <state>/board/ (scripts/softwarefactory/board.py). */
interface Status {
  id: string;
  stage: Stage;
  state: "running" | "waiting" | "done" | "failed";
  since: string;
  /** rewritten every 20 s while the pipeline runs */
  beat: string;
  command?: string;
  branch?: string;
  kind?: string;
  attempt?: number;
  max_attempts?: number;
  test_verdict?: string;
  report?: string;
  /** the number of the issue that asks for it */
  issue?: number;
  pr_url?: string;
}

/** An open issue of the product on GitHub, from <state>/board/issues.json (same file). */
interface Issue {
  number: number;
  title: string;
  body: string;
  url: string;
}

interface Requirement {
  title: string;
  kind?: string;
  description: string;
}

interface Placement {
  column: ColumnId;
  state: CardState;
  activity: string;
  since?: string;
}

const MAIN_BRANCH = "master";
const REQUIREMENT_FILE = /^requirements\/(REQ-\d{3,})-[^/]+\.md$/;
const BRANCH = /^REQ-\d{3,}-[a-z0-9]+(-[a-z0-9]+)*$/;
/** A running pipeline silent for longer than this was killed before it could record its end. */
const HEARTBEAT_TIMEOUT_MS = 90_000;
const MAX_COMMENT_LENGTH = 20_000;

const COLUMNS: Omit<Column, "cards">[] = [
  { id: "todo", title: "Todo" },
  { id: "progress", title: "In progress" },
  { id: "review", title: "In review", hint: "by the agents" },
  { id: "approval", title: "Waiting for approval", hint: "by you" },
  { id: "done", title: "Done" },
];

const STAGE_COLUMN: Record<Stage, ColumnId> = {
  check: "progress",
  implement: "progress",
  fix: "progress",
  test: "review",
  validate: "approval",
  merge: "review",
  regression: "review",
};

const STAGE_NAME: Record<Stage, string> = {
  check: "the consistency check",
  implement: "the implementation",
  fix: "the fix",
  test: "the candidate test",
  validate: "the validation",
  merge: "the merge",
  regression: "the regression tests",
};

function byId(a: Card, b: Card): number {
  return a.id.localeCompare(b.id, "en", { numeric: true });
}

function activity(status: Status): string {
  switch (status.stage) {
    case "check":
      return "Checking consistency";
    case "implement":
      return "Implementing";
    case "fix":
      if (status.test_verdict === "CONFLICT") return "Resolving a merge conflict";
      if (status.test_verdict === "REJECTED") return "Applying your review";
      return "Fixing the failed test";
    case "test":
      return "Testing the candidate merge";
    case "validate":
      return "Waiting for your approval";
    case "merge":
      return "Merging into master";
    case "regression":
      return "Running the regression tests";
  }
}

export function parseRequirement(text: string): Requirement {
  const frontmatter = /^---\n([\s\S]*?)\n---\n/.exec(text);
  const field = (name: string) =>
    new RegExp(`^${name}:[ \\t]*(.*?)[ \\t]*$`, "m")
      .exec(frontmatter?.[1] ?? "")?.[1]
      .replace(/^(["'])(.*)\1$/, "$2") || undefined;
  const body = text.slice(frontmatter?.[0].length ?? 0);
  const start = /^## Description[ \t]*\n/m.exec(body);
  let description = body.replace(/^# .*\n/m, "");
  if (start) {
    description = body.slice(start.index + start[0].length);
    const next = /^## /m.exec(description);
    if (next) description = description.slice(0, next.index);
  }
  return { title: field("title") ?? "", kind: field("kind"), description: description.trim() };
}

export class BoardReader {
  private readonly parsed = new Map<string, Requirement>();
  private readonly product: string;
  private readonly stateDir: string;
  private readonly productName: string;
  private readonly decisions: Decisions;

  constructor(product: string, stateDir: string, productName: string) {
    this.product = product;
    this.stateDir = stateDir;
    this.productName = productName;
    this.decisions = new Decisions(join(stateDir, "decisions"));
  }

  async read(): Promise<Board> {
    const now = Date.now();
    const [merged, changed, branches, statuses, issues, decisions] = await Promise.all([
      this.requirementBlobs(MAIN_BRANCH),
      this.changedRequirements(),
      this.unmergedBranches(),
      this.statuses(),
      this.issues(),
      this.decisions.read(now),
    ]);
    const cards = new Map<ColumnId, Card[]>(COLUMNS.map((column) => [column.id, []]));
    const ids = new Set([...merged.keys(), ...changed.keys(), ...branches.keys()]);
    // the issues that a card of a requirement stands for: the ID of a new requirement is the number of its
    // issue, and an update has an issue of its own
    const started = new Set([...ids].map((id) => Number(id.slice("REQ-".length))));
    for (const id of ids) {
      const status = statuses.get(id);
      const candidates = branches.get(id) ?? [];
      const branch = candidates.find((name) => name === status?.branch) ?? candidates[0];
      const requirement =
        changed.get(id) ?? (branch ? await this.onBranch(branch, id) : undefined) ?? (await this.blob(merged.get(id)));
      const pending = changed.has(id) || branch !== undefined;
      const placement = place(status, pending, merged.has(id), now);
      if (!placement) continue;
      const running = placement.state === "running" || placement.state === "waiting";
      if (status?.issue && (pending || running || status.state === "done")) started.add(status.issue);
      const attempt =
        status && (status.stage === "test" || status.stage === "fix") && status.max_attempts
          ? `${status.attempt}/${status.max_attempts}`
          : undefined;
      const waiting = placement.state === "waiting" && branch !== undefined;
      const refusal = branch ? decisions.refused.get(branch) : undefined;
      cards.get(placement.column)!.push({
        id,
        title: requirement?.title || branch || id,
        description: requirement?.description ?? "",
        kind: status?.kind ?? requirement?.kind,
        update: merged.has(id) && (pending || (running && status?.command === "update")),
        branch: branch ?? (running ? status?.branch : undefined),
        activity: placement.activity,
        state: placement.state,
        since: placement.since,
        attempt,
        report: status?.report,
        pullRequest: status?.pr_url,
        changes: waiting ? await changes(this.product, MAIN_BRANCH, branch) : undefined,
        decision: branch ? decisions.taken.get(branch) : undefined,
        // a refusal older than the wait is about a former wait of the branch
        refused:
          waiting && refusal && Date.parse(refusal.at) >= Date.parse(placement.since ?? "") ? refusal.message : undefined,
      });
    }
    for (const issue of issues.filter(({ number }) => !started.has(number))) {
      cards.get("todo")!.push({
        id: `#${issue.number}`,
        title: issue.title,
        description: issue.body.trim(),
        update: false,
        activity: "Not started",
        state: "idle",
        issue: issue.url,
      });
    }
    return {
      product: this.productName,
      decide: decisions.runner,
      columns: COLUMNS.map((column) => ({
        ...column,
        cards: cards
          .get(column.id)!
          .sort((a, b) => (column.id === "done" ? byId(b, a) : byId(a, b))),
      })),
    };
  }

  /** Records your decision on a branch waiting for your approval, for the factory to apply it. Returns
   * why it is not recorded, if it is not. */
  async decide(branch: string, decision: DecisionKind, comment: string): Promise<string | undefined> {
    comment = comment.trim();
    if (decision === "reject" && !comment) return "Write what the implementer has to change.";
    if (comment.length > MAX_COMMENT_LENGTH) return `Your remarks are longer than ${MAX_COMMENT_LENGTH} characters.`;
    const board = await this.read();
    if (!board.decide) {
      return "The factory does not take decisions from the board right now: start the dashboard again (/sf:dashboard).";
    }
    const card = board.columns.flatMap((column) => column.cards).find((card) => card.branch === branch);
    if (!card || card.state !== "waiting") return `${branch} is not waiting for your approval.`;
    if (card.decision) return `Your decision on ${branch} is being applied already.`;
    try {
      await this.decisions.record(branch, decision, decision === "reject" ? comment : "");
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === "EEXIST") return `Your decision on ${branch} is being applied already.`;
      throw error;
    }
    return undefined;
  }

  /** The diff of a REQ-* branch of the product, file by file. */
  async diff(branch: string): Promise<FileDiff[] | undefined> {
    if (!BRANCH.test(branch) || !(await gitOrEmpty(this.product, "rev-parse", "--verify", "--quiet", `refs/heads/${branch}`))) {
      return undefined;
    }
    return diff(this.product, MAIN_BRANCH, branch);
  }

  /** The requirement files of a commit, by ID: their blob. */
  private async requirementBlobs(ref: string): Promise<Map<string, string>> {
    const blobs = new Map<string, string>();
    for (const entry of (await gitOrEmpty(this.product, "ls-tree", "-z", ref, "requirements/")).split("\0")) {
      const [meta, path] = entry.split("\t");
      const match = path && REQUIREMENT_FILE.exec(path);
      if (match) blobs.set(match[1], meta.split(" ")[2]);
    }
    return blobs;
  }

  private async blob(sha: string | undefined): Promise<Requirement | undefined> {
    if (!sha) return undefined;
    let requirement = this.parsed.get(sha);
    if (!requirement) {
      requirement = parseRequirement(await git(this.product, "cat-file", "blob", sha));
      this.parsed.set(sha, requirement);
    }
    return requirement;
  }

  private async onBranch(branch: string, id: string): Promise<Requirement | undefined> {
    return this.blob((await this.requirementBlobs(branch)).get(id));
  }

  /** Requirements written or edited in the main checkout and not committed yet. */
  private async changedRequirements(): Promise<Map<string, Requirement>> {
    const changed = new Map<string, Requirement>();
    const entries = (
      await gitOrEmpty(this.product, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--", "requirements/")
    ).split("\0");
    for (let i = 0; i < entries.length; i++) {
      const code = entries[i].slice(0, 2);
      const match = REQUIREMENT_FILE.exec(entries[i].slice(3));
      if (code.startsWith("R") || code.startsWith("C")) i++; // the original path follows
      if (!match || code.includes("D")) continue;
      try {
        changed.set(match[1], parseRequirement(await readFile(join(this.product, match[0]), "utf8")));
      } catch {
        // removed in the meantime
      }
    }
    return changed;
  }

  /** The REQ-* branches not merged into master, by requirement ID. */
  private async unmergedBranches(): Promise<Map<string, string[]>> {
    const branches = new Map<string, string[]>();
    const names = await gitOrEmpty(
      this.product, "branch", "--no-merged", MAIN_BRANCH, "--format=%(refname:short)", "--list", "REQ-*",
    );
    for (const name of names.split("\n")) {
      const id = /^REQ-\d{3,}(?=-)/.exec(name)?.[0];
      if (id) branches.set(id, [...(branches.get(id) ?? []), name]);
    }
    return branches;
  }

  private async issues(): Promise<Issue[]> {
    try {
      return JSON.parse(await readFile(join(this.stateDir, "board", "issues.json"), "utf8")) as Issue[];
    } catch {
      return []; // the product is not on GitHub, or its issues were not read yet
    }
  }

  private async statuses(): Promise<Map<string, Status>> {
    const statuses = new Map<string, Status>();
    const dir = join(this.stateDir, "board");
    const files = await readdir(dir).catch(() => [] as string[]);
    for (const file of files.filter((name) => /^REQ-\d{3,}\.json$/.test(name))) {
      try {
        const status = JSON.parse(await readFile(join(dir, file), "utf8")) as Status;
        statuses.set(status.id, status);
      } catch {
        // being replaced
      }
    }
    return statuses;
  }
}

/** The column of a requirement. pending: it has a change not merged yet (an uncommitted file, or an
 * unmerged branch). A requirement with neither a pending change nor a merged version has no card. */
function place(status: Status | undefined, pending: boolean, merged: boolean, now: number): Placement | undefined {
  if (status?.state === "running" && now - Date.parse(status.beat) < HEARTBEAT_TIMEOUT_MS) {
    return { column: STAGE_COLUMN[status.stage], state: "running", activity: activity(status), since: status.since };
  }
  if (status?.state === "waiting" && pending) {
    return { column: "approval", state: "waiting", activity: activity(status), since: status.since };
  }
  const broken = status?.state === "failed" || status?.state === "running";
  const ended = status?.state === "failed" ? "Stopped during" : "Interrupted during";
  if (pending) {
    if (status && broken) {
      const since = status.state === "failed" ? status.since : status.beat;
      return { column: STAGE_COLUMN[status.stage], state: "stopped", activity: `${ended} ${STAGE_NAME[status.stage]}`, since };
    }
    return { column: "todo", state: "idle", activity: "Not started" };
  }
  if (!merged) return undefined;
  if (status && broken && status.stage === "regression") {
    const outcome = status.state === "failed" ? "failed" : "were interrupted";
    return { column: "done", state: "stopped", activity: `Merged, but the regression tests ${outcome}`, since: status.since };
  }
  return { column: "done", state: "idle", activity: "Merged" };
}

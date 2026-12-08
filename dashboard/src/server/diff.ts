import type { Changes, FileChange, FileDiff } from "../shared/board.ts";
import { git } from "./git.ts";

const STATUS: Record<string, FileChange["status"]> = {
  A: "added",
  M: "modified",
  D: "deleted",
  R: "renamed",
  C: "copied",
  T: "type changed",
};

// The product's own git configuration must not change the output, nor run a program of its own.
const DIFF = ["diff", "-M", "--no-color", "--no-ext-diff", "--no-textconv"];

/** What a branch changes since it left master: `git diff master...<branch>`, the diff shown before
 * a merge is approved. */
export async function changes(repo: string, base: string, branch: string): Promise<Changes> {
  const range = `${base}...${branch}`;
  const [names, counts] = await Promise.all([
    git(repo, ...DIFF, "--name-status", "-z", range),
    git(repo, ...DIFF, "--numstat", "-z", range),
  ]);
  const files: FileChange[] = [];
  // "<status>\0<path>\0", or "R<score>\0<from>\0<path>\0" for a rename or a copy
  const nameFields = names.split("\0");
  for (let i = 0; i < nameFields.length && nameFields[i]; ) {
    const letter = nameFields[i++][0];
    const from = letter === "R" || letter === "C" ? nameFields[i++] : undefined;
    files.push({ path: nameFields[i++], from, status: STATUS[letter] ?? "modified" });
  }
  // the same files in the same order: "<added>\t<removed>\t<path>\0", or "<added>\t<removed>\t\0<from>\0<path>\0";
  // "-" instead of the counts for a binary file
  const countFields = counts.split("\0");
  for (let i = 0, file = 0; i < countFields.length && countFields[i] && file < files.length; file++) {
    const [added, removed, path] = countFields[i++].split("\t");
    if (path === "") i += 2;
    if (added !== "-") Object.assign(files[file], { added: Number(added), removed: Number(removed) });
  }
  return {
    files,
    added: files.reduce((sum, file) => sum + (file.added ?? 0), 0),
    removed: files.reduce((sum, file) => sum + (file.removed ?? 0), 0),
  };
}

export async function diff(repo: string, base: string, branch: string): Promise<FileDiff[]> {
  const { files } = await changes(repo, base, branch);
  return Promise.all(
    files.map(async (file) => ({
      ...file,
      patch: await git(repo, ...DIFF, `${base}...${branch}`, "--", ...(file.from ? [file.from, file.path] : [file.path])),
    })),
  );
}

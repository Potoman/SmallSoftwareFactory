import { execFile } from "node:child_process";
import { promisify } from "node:util";

const execFileAsync = promisify(execFile);

/** Reads the product's repository. --no-optional-locks: never take the index lock that the
 * orchestrator, working in the same checkout, may need. */
export async function git(repo: string, ...args: string[]): Promise<string> {
  const { stdout } = await execFileAsync("git", ["-C", repo, "--no-optional-locks", ...args], {
    maxBuffer: 64 * 1024 * 1024,
  });
  return stdout;
}

/** The output of a git command that may fail for want of something to read, such as a repository
 * without any commit: empty then. */
export async function gitOrEmpty(repo: string, ...args: string[]): Promise<string> {
  try {
    return await git(repo, ...args);
  } catch {
    return "";
  }
}

import { useEffect, useMemo, useRef, useState } from "react";
import type { Changes, FileChange, FileDiff } from "../shared/board.ts";

/** Files listed on a card; the others are in the diff window. */
const LISTED_FILES = 10;
/** A longer patch, such as a lock file, is folded until asked for. */
const FOLDED_LINES = 400;

const LETTER: Record<FileChange["status"], string> = {
  added: "A",
  modified: "M",
  deleted: "D",
  renamed: "R",
  copied: "C",
  "type changed": "T",
};

interface PatchLine {
  kind: "hunk" | "add" | "del" | "context" | "note";
  text: string;
  old?: number;
  new?: number;
}

/** The files a branch waiting for approval changes, as `git diff --stat` lists them. */
export function ChangeList({ changes, onOpen }: { changes: Changes; onOpen: (path: string) => void }) {
  const { files } = changes;
  const hidden = files.length - LISTED_FILES;
  return (
    <div className="changes">
      <p className="changes-summary">
        {files.length} {files.length === 1 ? "file" : "files"} changed <Counts added={changes.added} removed={changes.removed} />
      </p>
      <ul>
        {files.slice(0, LISTED_FILES).map((file) => (
          <li key={file.path}>
            <button type="button" className="file-row" onClick={() => onOpen(file.path)} title={describe(file)}>
              <Status status={file.status} />
              <FilePath file={file} />
              <FileCounts file={file} />
            </button>
          </li>
        ))}
      </ul>
      {hidden > 0 && (
        <button type="button" className="more" onClick={() => onOpen(files[LISTED_FILES].path)}>
          and {hidden} more {hidden === 1 ? "file" : "files"}
        </button>
      )}
    </div>
  );
}

/** The whole diff of a branch, `git diff master...<branch>`, open at one of its files. */
export function DiffDialog({ branch, path, onClose }: { branch: string; path: string; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [files, setFiles] = useState<FileDiff[]>();
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    dialog.current?.showModal();
  }, []);

  useEffect(() => {
    let closed = false;
    fetch(`/api/diff?branch=${encodeURIComponent(branch)}`)
      .then((response) => (response.ok ? (response.json() as Promise<FileDiff[]>) : Promise.reject()))
      .then((loaded) => !closed && setFiles(loaded))
      .catch(() => !closed && setFailed(true));
    return () => {
      closed = true;
    };
  }, [branch]);

  useEffect(() => {
    if (files) document.getElementById(anchor(path))?.scrollIntoView();
  }, [files, path]);

  const added = files?.reduce((sum, file) => sum + (file.added ?? 0), 0) ?? 0;
  const removed = files?.reduce((sum, file) => sum + (file.removed ?? 0), 0) ?? 0;
  return (
    <dialog
      ref={dialog}
      className="diff"
      aria-label={`Changes of ${branch}`}
      onClose={onClose}
      // a click outside the window lands on the dialog itself, behind its content
      onClick={(event) => event.target === dialog.current && dialog.current.close()}
    >
      <div className="diff-content">
        <header className="diff-head">
          <h2>git diff master...{branch}</h2>
          {files && (
            <span className="changes-summary">
              {files.length} {files.length === 1 ? "file" : "files"} changed <Counts added={added} removed={removed} />
            </span>
          )}
          <button type="button" className="close" onClick={() => dialog.current?.close()} aria-label="Close">
            ×
          </button>
        </header>
        {failed ? (
          <p className="diff-note">The diff of {branch} could not be read: the branch may have been merged or removed.</p>
        ) : !files ? (
          <p className="diff-note">Loading…</p>
        ) : (
          files.map((file) => <FileView key={file.path} file={file} />)
        )}
      </div>
    </dialog>
  );
}

function FileView({ file }: { file: FileDiff }) {
  const lines = useMemo(() => parsePatch(file.patch), [file.patch]);
  const [unfolded, setUnfolded] = useState(lines.length <= FOLDED_LINES);
  return (
    <section className="file" id={anchor(file.path)}>
      <h3>
        <Status status={file.status} />
        <FilePath file={file} />
        <FileCounts file={file} />
      </h3>
      {lines.length === 0 ? (
        <p className="diff-note">{file.added === undefined ? "Binary file." : "Its content does not change."}</p>
      ) : unfolded ? (
        <div className="patch-scroll">
          <table className="patch">
            <tbody>
              {lines.map((line, index) => (
                <tr key={index} className={line.kind}>
                  <td className="num">{line.old}</td>
                  <td className="num">{line.new}</td>
                  <td className="code">{line.text}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <button type="button" className="more unfold" onClick={() => setUnfolded(true)}>
          Show this diff ({lines.length} lines)
        </button>
      )}
    </section>
  );
}

/** The hunks of a one-file patch, with the line numbers of the old and the new version. */
function parsePatch(patch: string): PatchLine[] {
  const lines: PatchLine[] = [];
  let old = 0;
  let next = 0;
  let inHunk = false;
  for (const text of patch.split("\n")) {
    const hunk = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(text);
    if (hunk) {
      old = Number(hunk[1]);
      next = Number(hunk[2]);
      inHunk = true;
      lines.push({ kind: "hunk", text });
    } else if (!inHunk) {
      continue; // the header: diff --git, index, --- and +++
    } else if (text.startsWith("+")) {
      lines.push({ kind: "add", text, new: next++ });
    } else if (text.startsWith("-")) {
      lines.push({ kind: "del", text, old: old++ });
    } else if (text.startsWith(" ")) {
      lines.push({ kind: "context", text, old: old++, new: next++ });
    } else if (text.startsWith("\\")) {
      lines.push({ kind: "note", text });
    }
  }
  return lines;
}

function Status({ status }: { status: FileChange["status"] }) {
  return (
    <span className={`status ${status.replace(" ", "-")}`} title={status}>
      {LETTER[status]}
    </span>
  );
}

function FilePath({ file }: { file: FileChange }) {
  const slash = file.path.lastIndexOf("/") + 1;
  return (
    <span className="path">
      {file.from && <span className="dir">{file.from} → </span>}
      <span className="dir">{file.path.slice(0, slash)}</span>
      {file.path.slice(slash)}
    </span>
  );
}

function FileCounts({ file }: { file: FileChange }) {
  if (file.added === undefined) return <span className="counts dir">binary</span>;
  return <Counts added={file.added} removed={file.removed ?? 0} />;
}

function Counts({ added, removed }: { added: number; removed: number }) {
  return (
    <span className="counts">
      {added > 0 && <span className="add">+{added}</span>}
      {added > 0 && removed > 0 && " "}
      {removed > 0 && <span className="del">−{removed}</span>}
    </span>
  );
}

function describe(file: FileChange): string {
  const counts = file.added === undefined ? "binary" : `${file.added} added, ${file.removed} removed`;
  return `${file.status}${file.from ? ` from ${file.from}` : ""}, ${counts}: show its diff`;
}

function anchor(path: string): string {
  return `diff-${path}`;
}

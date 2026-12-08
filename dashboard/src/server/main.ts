import { readFile } from "node:fs/promises";
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { basename, extname, join, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import type { DecisionRequest } from "../shared/board.ts";
import { BoardReader } from "./board.ts";

const PORT = 8085;
const PRODUCT = process.env.SF_PRODUCT_DIR ?? "/product";
const STATE = process.env.SF_STATE_DIR ?? "/state";
const PAGE = fileURLToPath(new URL("../../dist/", import.meta.url));
// Only requests made to localhost are served: a web page cannot read the board by pointing a domain
// of its own at this address (DNS rebinding).
const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]"]);
const MAX_BODY_BYTES = 64 * 1024;
const TYPES: Record<string, string> = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".svg": "image/svg+xml",
};

const board = new BoardReader(PRODUCT, STATE, process.env.SF_PRODUCT_NAME ?? basename(PRODUCT));

function send(response: ServerResponse, status: number, type: string, body: string | Buffer): void {
  response.writeHead(status, { "Content-Type": type, "Cache-Control": "no-cache" });
  response.end(body);
}

async function sendFile(response: ServerResponse, path: string, type: string): Promise<void> {
  let body: Buffer;
  try {
    body = await readFile(path);
  } catch {
    send(response, 404, "text/plain; charset=utf-8", "Not found");
    return;
  }
  send(response, 200, type, body);
}

/** A decision is taken by the board's own page only: another site open in the browser can post to
 * localhost, but its requests carry its own origin. */
function fromBoard(request: IncomingMessage): boolean {
  const site = request.headers["sec-fetch-site"];
  return request.headers.origin === `http://${request.headers.host}` && (site === undefined || site === "same-origin");
}

async function readBody(request: IncomingMessage): Promise<string | undefined> {
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of request as AsyncIterable<Buffer>) {
    size += chunk.length;
    if (size > MAX_BODY_BYTES) return undefined;
    chunks.push(chunk);
  }
  return Buffer.concat(chunks).toString("utf8");
}

function parseDecision(body: string): DecisionRequest | undefined {
  try {
    const { branch, decision, comment } = JSON.parse(body) as Partial<DecisionRequest>;
    if (typeof branch === "string" && (decision === "approve" || decision === "reject") && typeof comment === "string") {
      return { branch, decision, comment };
    }
  } catch {
    // not JSON
  }
  return undefined;
}

async function decide(request: IncomingMessage, response: ServerResponse): Promise<void> {
  if (!fromBoard(request)) {
    send(response, 403, "text/plain; charset=utf-8", "Decisions are taken on the board's own page.");
    return;
  }
  if (!request.headers["content-type"]?.startsWith("application/json")) {
    send(response, 415, "text/plain; charset=utf-8", "A decision is sent as JSON.");
    return;
  }
  const body = await readBody(request);
  const decision = body === undefined ? undefined : parseDecision(body);
  if (!decision) {
    send(response, 400, "text/plain; charset=utf-8", "Not a decision.");
    return;
  }
  const refused = await board.decide(decision.branch, decision.decision, decision.comment);
  if (refused) send(response, 409, "text/plain; charset=utf-8", refused);
  else send(response, 202, "application/json", JSON.stringify(decision));
}

const server = createServer(async (request, response) => {
  try {
    const host = new URL(`http://${request.headers.host ?? ""}`).hostname;
    if (!LOCAL_HOSTS.has(host)) {
      send(response, 403, "text/plain; charset=utf-8", "The dashboard only answers on localhost.");
      return;
    }
    const { pathname, searchParams } = new URL(request.url ?? "/", "http://localhost");
    if (request.method === "POST" && pathname === "/api/decision") {
      await decide(request, response);
      return;
    }
    if (request.method !== "GET") {
      send(response, 405, "text/plain; charset=utf-8", "Method not allowed");
      return;
    }
    if (pathname === "/api/board") {
      send(response, 200, "application/json", JSON.stringify(await board.read()));
      return;
    }
    if (pathname === "/api/diff") {
      const files = await board.diff(searchParams.get("branch") ?? "");
      if (files) send(response, 200, "application/json", JSON.stringify(files));
      else send(response, 404, "text/plain; charset=utf-8", "No such branch");
      return;
    }
    const report = /^\/reports\/([\w.-]+\.md)$/.exec(pathname);
    if (report) {
      await sendFile(response, join(STATE, "reports", report[1]), "text/plain; charset=utf-8");
      return;
    }
    const file = resolve(PAGE, `.${pathname === "/" ? "/index.html" : pathname}`);
    if (!file.startsWith(PAGE.endsWith(sep) ? PAGE : PAGE + sep)) {
      send(response, 404, "text/plain; charset=utf-8", "Not found");
      return;
    }
    await sendFile(response, file, TYPES[extname(file)] ?? "application/octet-stream");
  } catch (error) {
    console.error(error);
    send(response, 500, "text/plain; charset=utf-8", "The dashboard could not read the product.");
  }
});

server.listen(PORT, () => console.log(`Dashboard of ${PRODUCT} on port ${PORT}`));

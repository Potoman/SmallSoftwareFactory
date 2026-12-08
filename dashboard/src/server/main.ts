import { readFile } from "node:fs/promises";
import { createServer, type ServerResponse } from "node:http";
import { basename, extname, join, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { BoardReader } from "./board.ts";

const PORT = 8085;
const PRODUCT = process.env.SF_PRODUCT_DIR ?? "/product";
const STATE = process.env.SF_STATE_DIR ?? "/state";
const PAGE = fileURLToPath(new URL("../../dist/", import.meta.url));
// Only requests made to localhost are served: a web page cannot read the board by pointing a domain
// of its own at this address (DNS rebinding).
const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]"]);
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

const server = createServer(async (request, response) => {
  try {
    const host = new URL(`http://${request.headers.host ?? ""}`).hostname;
    if (!LOCAL_HOSTS.has(host)) {
      send(response, 403, "text/plain; charset=utf-8", "The dashboard only answers on localhost.");
      return;
    }
    if (request.method !== "GET") {
      send(response, 405, "text/plain; charset=utf-8", "Method not allowed");
      return;
    }
    const { pathname, searchParams } = new URL(request.url ?? "/", "http://localhost");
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

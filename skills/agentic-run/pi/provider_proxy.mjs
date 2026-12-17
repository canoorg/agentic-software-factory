import { execFileSync } from "node:child_process";
import { timingSafeEqual } from "node:crypto";
import { lookup } from "node:dns/promises";
import { mkdirSync, readFileSync, symlinkSync } from "node:fs";
import http from "node:http";
import https from "node:https";

const [upstream, alias, seconds, model, requests, bodyBytes] = process.argv.slice(2);
const PATH = "/v1/responses";
const PASSED_HEADERS = ["accept", "content-type", "user-agent"];
const TOKEN_MINUTES = 5;
const UPSTREAM_IDLE_MS = 300000;
const key = Buffer.from(readFileSync("/session-key", "utf8").trim());
const signin = "/tmp/pi-signin";
mkdirSync(signin, { recursive: true });
symlinkSync("/signin/auth.json", signin + "/auth.json");
let held = { token: "", until: 0 };
let served = 0;

function bearer() {
  if (Date.now() < held.until) return held.token;
  const token = execFileSync("pi", ["auth", "print-bearer-token", "--provider", "openai", "--min-expiry", "10m"], {
    env: { ...process.env, PI_CODING_AGENT_DIR: signin }, encoding: "utf8", timeout: 60000, stdio: ["ignore", "pipe", "ignore"],
  }).trim();
  held = { token, until: Date.now() + TOKEN_MINUTES * 60000 };
  return token;
}

function carriesKey(request) {
  const given = Buffer.from(String(request.headers.authorization || "").split(".").pop());
  return given.length === key.length && timingSafeEqual(given, key);
}

function refusal(body) {
  if (body === null || typeof body !== "object" || Array.isArray(body)) return "the body is no object";
  if (body.background || body.store !== false || "previous_response_id" in body || "conversation" in body) {
    return "no background or stored run";
  }
  const nodes = [body];
  while (nodes.length) {
    const node = nodes.pop();
    if (node === null || typeof node !== "object") continue;
    if (Array.isArray(node.tools) && node.tools.some((tool) => tool?.type !== "function")) return "function tools only";
    if ("file_url" in node || "file_id" in node) return "no file the provider fetches";
    if ("image_url" in node && !String(node.image_url).startsWith("data:")) return "no image the provider fetches";
    nodes.push(...Object.values(node));
  }
  return "";
}

function reportAnswers(answer) {
  let pending = "";
  const decoder = new TextDecoder();
  answer.on("data", (chunk) => {
    const events = (pending + decoder.decode(chunk, { stream: true })).split("\n\n");
    pending = events.pop();
    for (const line of events.flatMap((e) => e.split("\n")).filter((l) => l.startsWith("data: "))) {
      let event;
      try {
        event = JSON.parse(line.slice(6));
      } catch {
        continue;
      }
      if (event.type === "response.completed") {
        console.log(JSON.stringify({ model: event.response.model, output_tokens: event.response.usage?.output_tokens ?? null }));
      }
    }
  });
}

function forward(body, request, response) {
  let token;
  try {
    token = bearer();
  } catch {
    response.writeHead(502).end("the sign-in gave no token");
    return;
  }
  const data = Buffer.from(JSON.stringify({ ...body, model }));
  const headers = Object.fromEntries(PASSED_HEADERS.filter((name) => request.headers[name]).map((name) => [name, request.headers[name]]));
  const target = new URL(upstream + PATH);
  Object.assign(headers, { host: target.host, authorization: "Bearer " + token, "accept-encoding": "identity", "content-length": data.length });
  const out = (target.protocol === "https:" ? https : http).request(target, { method: "POST", headers, timeout: UPSTREAM_IDLE_MS }, (answer) => {
    response.writeHead(answer.statusCode, answer.headers);
    reportAnswers(answer);
    answer.pipe(response);
  });
  out.on("timeout", () => out.destroy(new Error("timeout")));
  out.on("error", () => response.destroy());
  out.end(data);
}

function refuse(response, status, reason) {
  response.writeHead(status, { "content-type": "text/plain" }).end(reason);
}

const { address } = await lookup(alias);
http.createServer((request, response) => {
  if (request.method !== "POST" || request.url !== PATH || !carriesKey(request)) {
    refuse(response, 403, "");
    return;
  }
  const chunks = [];
  let size = 0;
  request.on("data", (chunk) => {
    size += chunk.length;
    if (size <= Number(bodyBytes)) chunks.push(chunk);
  });
  request.on("end", () => {
    if (size > Number(bodyBytes)) {
      refuse(response, 413, "the body is over " + bodyBytes + " bytes");
      return;
    }
    let body;
    try {
      body = JSON.parse(Buffer.concat(chunks).toString("utf8"));
    } catch {
      refuse(response, 400, "the body is no JSON");
      return;
    }
    const reason = refusal(body);
    if (reason) {
      refuse(response, 403, reason);
      return;
    }
    if (++served > Number(requests)) {
      refuse(response, 429, "the session used its " + requests + " requests");
      return;
    }
    forward(body, request, response);
  });
}).listen(8080, address);
setTimeout(() => process.exit(0), Number(seconds) * 1000);

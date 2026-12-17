import { execFileSync } from "node:child_process";
import { timingSafeEqual } from "node:crypto";
import { lookup } from "node:dns/promises";
import { mkdirSync, readFileSync, symlinkSync } from "node:fs";
import http from "node:http";
import https from "node:https";

const [upstream, alias, seconds] = process.argv.slice(2);
const PATH = "/backend-api/codex/responses";
const TOKEN_MINUTES = 5;
const BODY_BYTES = 32 * 1024 * 1024;
const UPSTREAM_IDLE_MS = 300000;
const key = Buffer.from(readFileSync("/session-key", "utf8").trim());
const signin = "/tmp/pi-signin";
mkdirSync(signin, { recursive: true });
symlinkSync("/signin/auth.json", signin + "/auth.json");
let held = { token: "", until: 0 };

function bearer() {
  if (Date.now() < held.until) return held.token;
  const token = execFileSync("pi", ["auth", "print-bearer-token", "--provider", "openai-codex", "--min-expiry", "10m"], {
    env: { ...process.env, PI_CODING_AGENT_DIR: signin }, encoding: "utf8", timeout: 60000, stdio: ["ignore", "pipe", "ignore"],
  }).trim();
  held = { token, until: Date.now() + TOKEN_MINUTES * 60000 };
  return token;
}

function account(token) {
  return JSON.parse(Buffer.from(token.split(".")[1], "base64url").toString())["https://api.openai.com/auth"].chatgpt_account_id;
}

function carriesKey(request) {
  const given = Buffer.from(String(request.headers.authorization || "").split(".").pop());
  return given.length === key.length && timingSafeEqual(given, key);
}

function forward(request, response) {
  let token;
  try {
    token = bearer();
  } catch {
    response.writeHead(502).end("the sign-in gave no token");
    return;
  }
  const target = new URL(upstream + PATH);
  const headers = { ...request.headers, host: target.host, authorization: "Bearer " + token, "chatgpt-account-id": account(token) };
  const out = (target.protocol === "https:" ? https : http).request(target, { method: "POST", headers, timeout: UPSTREAM_IDLE_MS }, (answer) => {
    response.writeHead(answer.statusCode, answer.headers);
    answer.pipe(response);
  });
  out.on("timeout", () => out.destroy(new Error("timeout")));
  out.on("error", () => response.destroy());
  let size = 0;
  request.on("data", (chunk) => {
    size += chunk.length;
    if (size > BODY_BYTES) {
      out.destroy(new Error("too large"));
      response.writeHead(413).end();
    }
  });
  request.pipe(out);
}

const { address } = await lookup(alias);
http.createServer((request, response) => {
  if (request.method !== "POST" || request.url !== PATH || !carriesKey(request)) {
    response.writeHead(403).end();
    return;
  }
  forward(request, response);
}).listen(8080, address);
setTimeout(() => process.exit(0), Number(seconds) * 1000);

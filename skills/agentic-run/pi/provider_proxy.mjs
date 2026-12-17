import { execFileSync } from "node:child_process";
import { mkdirSync, symlinkSync } from "node:fs";
import http from "node:http";
import https from "node:https";

const [upstream, seconds] = process.argv.slice(2);
const PATH = "/backend-api/codex/responses";
const TOKEN_MINUTES = 5;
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

http.createServer((request, response) => {
  if (request.method !== "POST" || request.url !== PATH) {
    response.writeHead(403).end("only POST " + PATH);
    return;
  }
  let token;
  try {
    token = bearer();
  } catch {
    response.writeHead(502).end("the sign-in gave no token");
    return;
  }
  const target = new URL(upstream + PATH);
  const headers = { ...request.headers, host: target.host, authorization: "Bearer " + token, "chatgpt-account-id": account(token) };
  const forward = (target.protocol === "https:" ? https : http).request(target, { method: "POST", headers, timeout: 300000 }, (answer) => {
    response.writeHead(answer.statusCode, answer.headers);
    answer.pipe(response);
  });
  forward.on("timeout", () => forward.destroy(new Error("timeout")));
  forward.on("error", () => response.destroy());
  request.pipe(forward);
}).listen(8080);
setTimeout(() => process.exit(0), Number(seconds) * 1000);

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

class Refused extends Error {}

const TOP_KEYS = ["model", "input", "stream", "store", "prompt_cache_key", "reasoning", "include", "tools", "tool_choice"];
const ROLES = ["developer", "system", "user", "assistant"];
const EFFORTS = ["minimal", "low", "medium", "high", "xhigh", "max"];
const DETAILS = ["auto", "low", "high"];
const PHASES = ["commentary", "final_answer"];
const STATUSES = ["completed", "incomplete", "in_progress"];
const ENCRYPTED_REASONING = "reasoning.encrypted_content";

function check(holds, reason) {
  if (!holds) throw new Refused(reason);
}

const isText = (value) => typeof value === "string";
const given = (value) => value !== undefined && value !== null;

function only(value, keys, what) {
  check(value !== null && typeof value === "object" && !Array.isArray(value), what + " is no object");
  const extra = Object.keys(value).filter((name) => !keys.includes(name));
  check(!extra.length, what + " carries " + extra.join(", "));
  return value;
}

function listOf(value, each, what) {
  check(Array.isArray(value), what + " is no list");
  return value.map(each);
}

function text(value, what) {
  check(isText(value), what + " is no text");
  return value;
}

function oneOf(value, allowed, what) {
  check(allowed.includes(value), what + " is none of " + allowed.join(", "));
  return value;
}

function optional(source, target, name, plain) {
  if (given(source[name])) target[name] = plain(source[name], name);
}

function part(value) {
  if (value?.type === "input_text") {
    only(value, ["type", "text"], "a text part");
    return { type: "input_text", text: text(value.text, "text") };
  }
  if (value?.type === "output_text") {
    only(value, ["type", "text", "annotations"], "a text part");
    check(!given(value.annotations) || (Array.isArray(value.annotations) && !value.annotations.length), "an annotation");
    return { type: "output_text", text: text(value.text, "text"), annotations: [] };
  }
  only(value, ["type", "image_url", "detail"], "a content part");
  check(value.type === "input_image", "no content part of type " + value.type);
  check(isText(value.image_url) && value.image_url.startsWith("data:"), "an image only as a data: URL");
  const out = { type: "input_image", image_url: value.image_url };
  optional(value, out, "detail", (detail) => oneOf(detail, DETAILS, "detail"));
  return out;
}

function content(value) {
  return isText(value) ? value : listOf(value, part, "content");
}

function summary(value, type) {
  only(value, ["type", "text"], "a reasoning part");
  check(value.type === type, "no reasoning part of type " + value.type);
  return { type, text: text(value.text, "text") };
}

const ITEMS = {
  message(item) {
    only(item, ["type", "role", "content", "id", "status", "phase"], "a message");
    const out = { role: oneOf(item.role, ROLES, "role"), content: content(item.content) };
    if (given(item.type)) out.type = "message";
    optional(item, out, "id", text);
    optional(item, out, "status", (status) => oneOf(status, STATUSES, "status"));
    optional(item, out, "phase", (phase) => oneOf(phase, PHASES, "phase"));
    return out;
  },
  function_call(item) {
    only(item, ["type", "id", "call_id", "name", "arguments", "status"], "a function call");
    const out = { type: "function_call", call_id: text(item.call_id, "call_id"), name: text(item.name, "name"),
      arguments: text(item.arguments, "arguments") };
    optional(item, out, "id", text);
    optional(item, out, "status", (status) => oneOf(status, STATUSES, "status"));
    return out;
  },
  function_call_output(item) {
    only(item, ["type", "call_id", "output"], "a function call output");
    return { type: "function_call_output", call_id: text(item.call_id, "call_id"), output: content(item.output) };
  },
  reasoning(item) {
    only(item, ["type", "id", "summary", "encrypted_content", "content", "status"], "a reasoning item");
    const out = { type: "reasoning", summary: listOf(item.summary, (s) => summary(s, "summary_text"), "summary") };
    optional(item, out, "id", text);
    optional(item, out, "encrypted_content", text);
    optional(item, out, "content", (parts) => listOf(parts, (s) => summary(s, "reasoning_text"), "content"));
    optional(item, out, "status", (status) => oneOf(status, STATUSES, "status"));
    return out;
  },
};

function inputItem(value) {
  const type = given(value?.type) ? value.type : "message";
  check(Object.hasOwn(ITEMS, type), "no input item of type " + type);
  return ITEMS[type](value);
}

function functionTool(value) {
  only(value, ["type", "name", "description", "parameters", "strict"], "a tool");
  check(value.type === "function", "function tools only");
  check(value.parameters !== null && typeof value.parameters === "object" && !Array.isArray(value.parameters), "parameters");
  const out = { type: "function", name: text(value.name, "name"), parameters: value.parameters };
  optional(value, out, "description", text);
  optional(value, out, "strict", (strict) => oneOf(strict, [true, false], "strict"));
  return out;
}

function toolChoice(value) {
  if (isText(value)) return oneOf(value, ["auto", "none", "required"], "tool_choice");
  only(value, ["type", "name"], "tool_choice");
  check(value.type === "function", "tool_choice of a function only");
  return { type: "function", name: text(value.name, "name") };
}

function plainBody(body) {
  only(body, TOP_KEYS, "the body");
  check(body.store === false && body.stream === true, "a streamed run that is not stored only");
  const out = { model, input: listOf(body.input, inputItem, "input"), stream: true, store: false };
  optional(body, out, "prompt_cache_key", (key) => {
    check(isText(key) && key.length <= 64, "prompt_cache_key");
    return key;
  });
  optional(body, out, "reasoning", (reasoning) => {
    only(reasoning, ["effort", "summary"], "reasoning");
    const plain = { effort: oneOf(reasoning.effort, EFFORTS, "effort") };
    optional(reasoning, plain, "summary", (value) => oneOf(value, ["auto"], "summary"));
    return plain;
  });
  optional(body, out, "include", (include) => {
    check(Array.isArray(include) && include.length === 1 && include[0] === ENCRYPTED_REASONING, "include");
    return [ENCRYPTED_REASONING];
  });
  optional(body, out, "tools", (tools) => listOf(tools, functionTool, "tools"));
  optional(body, out, "tool_choice", toolChoice);
  return out;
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
      if (event?.type === "response.completed") {
        const named = event.response?.model;
        const tokens = event.response?.usage?.output_tokens;
        console.log(JSON.stringify({ model: isText(named) ? named : null, output_tokens: Number.isInteger(tokens) ? tokens : null }));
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
  const data = Buffer.from(JSON.stringify(body));
  const headers = Object.fromEntries(PASSED_HEADERS.filter((name) => request.headers[name]).map((name) => [name, request.headers[name]]));
  const target = new URL(upstream + PATH);
  Object.assign(headers, { host: target.host, authorization: "Bearer " + token, "accept-encoding": "identity", "content-length": data.length });
  const out = (target.protocol === "https:" ? https : http).request(target, { method: "POST", headers, timeout: UPSTREAM_IDLE_MS }, (answer) => {
    response.writeHead(answer.statusCode, answer.headers);
    answer.on("error", () => response.destroy());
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

function answerBody(raw, request, response) {
  let body;
  try {
    body = plainBody(JSON.parse(raw.toString("utf8")));
  } catch (error) {
    refuse(response, error instanceof Refused ? 403 : 400, error instanceof Refused ? error.message : "the body is no plain JSON");
    return;
  }
  if (++served > Number(requests)) {
    refuse(response, 429, "the session used its " + requests + " requests");
    return;
  }
  forward(body, request, response);
}

const { address } = await lookup(alias);
http.createServer((request, response) => {
  request.on("error", () => response.destroy());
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
    try {
      if (size > Number(bodyBytes)) refuse(response, 413, "the body is over " + bodyBytes + " bytes");
      else answerBody(Buffer.concat(chunks), request, response);
    } catch {
      if (response.headersSent) response.destroy();
      else refuse(response, 502, "the request could not be passed on");
    }
  });
}).listen(8080, address);
setTimeout(() => process.exit(0), Number(seconds) * 1000);

import json
import os
import re
import uuid


def fields(**properties):
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def array(item):
    return {"type": "array", "items": item}


STRING = {"type": "string"}
INTEGER = {"type": "integer"}
BOOLEAN = {"type": "boolean"}
SHA = array(fields(repo=STRING, sha=STRING))
SCHEMAS = {
    "worker": fields(state=STRING, blocker=STRING, result=fields(
        status={"type": "string", "enum": ["ready", "blocked"]}, summary=STRING, commit=STRING,
        leftovers=array(STRING), decisions=array(STRING), files=array(fields(repo=STRING, paths=array(STRING))))),
    "preflight": fields(criteria=array(fields(n=INTEGER, provable=BOOLEAN, reason=STRING))),
    "acceptance": fields(sha=SHA, criteria=array(fields(text=STRING, passed=BOOLEAN, evidence=STRING, environment=BOOLEAN))),
    "review": fields(sha=SHA, round=INTEGER, findings=array(fields(
        severity={"type": "string", "enum": ["blocker", "major", "minor"]}, file=STRING, line=INTEGER,
        problem=STRING, scenario=STRING, suggestion=STRING)), fixed=INTEGER, withdrawn=INTEGER, read=array(STRING),
        assumption=STRING, unproven=array(STRING)),
}
OUTPUT_INSTRUCTIONS = {
    "worker": "Edit only the named ticket worktrees. Do not write run files, stage files, commit or push. "
              "Return state (Markdown), blocker (Markdown or empty when ready), and result in your final JSON. "
              "For each repo you changed, list all and only intended changed file paths, including deletions, "
              "relative to its worktree, as {\"repo\":\"repo-name\",\"paths\":[\"path\"]} in result.files. "
              "The runner records the result, commits those changes and handles authorized branch pushes.",
    "preflight": "This is preflight only. Return the criteria in your final JSON. Do not run checks or write files.",
    "acceptance": "Return acceptance.json as your final JSON. Do not write files. Return sha as a list of "
                  "{\"repo\":\"repo-name\",\"sha\":\"full HEAD commit\"} for every repo.",
    "review": "Return review.json as your final JSON. Do not write files. Return sha as a list of "
              "{\"repo\":\"repo-name\",\"sha\":\"full HEAD commit\"} for every repo.",
}


RESET = re.compile(r"try again at ((?:[A-Z][a-z]{2} \d{1,2}(?:st|nd|rd|th), \d{4} )?\d{1,2}:\d{2} [AP]M)", re.I)
SYSTEM_PATHS = ("/usr", "/opt", "/etc", "/Library", "/Applications/Xcode.app", "/private/etc", "/private/var/select",
                "/private/var/db")
SHARED_TMP = ("/private/tmp", "/private/var/tmp")
PRINCIPLES = "Read ~/.claude/PRINCIPLES.md completely before anything else. It holds the rules of this installation.\n\n"


def permissions(role, readable, own_tmp):
    """The boundary of a Codex role is the sandbox of the CLI: its hook does not see what is typed into a running shell.
    Nothing is readable but the system and the paths named, the home least of all; only a worker writes, in its
    worktrees, and every role in the temporary folder of its session. The shared temporary folders, which the system rule
    opens, are closed by name."""
    rules = {path: "read" for path in (*SYSTEM_PATHS, *readable) if os.path.exists(path)}
    rules.update({path: "deny" for path in SHARED_TMP if os.path.exists(path)})
    rules.update({":minimal": "read", ":workspace_roots": "write" if role == "worker" else "read", own_tmp: "write"})
    table = ",".join("%s=%s" % (json.dumps(path), json.dumps(rule)) for path, rule in rules.items())
    return ["-c", 'default_permissions="factory"', "-c", "permissions.factory.filesystem={%s}" % table,
            "-c", "permissions.factory.network.enabled=false", "-c", "agents.enabled=false"]


def command(cli, model, effort, role, worktrees, schema_path):
    cmd = [cli, "--ask-for-approval", "never", "exec", "--json", "--ephemeral", "--model", model, "-c",
           "model_reasoning_effort=" + json.dumps(effort), "--output-schema", schema_path]
    if role == "worker":
        for path in worktrees[1:]:
            cmd.extend(("--add-dir", path))
    return cmd


def prompt(task, role, role_file):
    with open(role_file, encoding="utf-8") as f:
        instructions = f.read()
    if instructions.startswith("---\n"):
        instructions = instructions.split("\n---\n", 1)[-1]
    return PRINCIPLES + instructions + "\n\n" + task + "\n\nCodex session requirements override any conflicting role or task instructions. " + OUTPUT_INSTRUCTIONS[role]


def conforms(value, schema):
    kind = schema["type"]
    if kind == "object":
        return (type(value) is dict and value.keys() == schema["properties"].keys()
                and all(conforms(value[key], rule) for key, rule in schema["properties"].items()))
    if kind == "array":
        return type(value) is list and all(conforms(item, schema["items"]) for item in value)
    return type(value) is {"boolean": bool, "integer": int, "string": str}[kind] and (
        "enum" not in schema or value in schema["enum"])


def role_result(role, message):
    try:
        result = json.loads(message)
    except (TypeError, ValueError, RecursionError):
        result = None
    if not conforms(result, SCHEMAS[role]):
        raise ValueError(f"Codex did not return valid {role} JSON")
    if "sha" in result:
        shas = {item["repo"]: item["sha"] for item in result["sha"]}
        if len(shas) != len(result["sha"]) or not all(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha) for sha in shas.values()):
            raise ValueError(f"Codex returned invalid commit evidence for {role}")
        result["sha"] = shas
    if role == "worker" and result["result"]["status"] == "blocked" and not result["blocker"].strip():
        raise ValueError("Codex returned a blocked worker result without the blocker")
    return result


def usage_of(event):
    usage = event.get("usage")
    required = ("input_tokens", "cached_input_tokens", "output_tokens")
    if not isinstance(usage, dict) or any(type(usage.get(key)) is not int or usage[key] < 0 for key in required):
        raise ValueError("Codex reported invalid token usage")
    cached = usage["cached_input_tokens"]
    if cached > usage["input_tokens"]:
        raise ValueError("Codex reported invalid cached token usage")
    written = usage.get("cache_write_input_tokens", 0)
    if type(written) is not int or not 0 <= written <= usage["input_tokens"] - cached:
        raise ValueError("Codex reported invalid cache write token usage")
    return {"input_tokens": usage["input_tokens"] - cached - written, "cache_read_input_tokens": cached,
            "cache_creation_input_tokens": written, "output_tokens": usage["output_tokens"]}


def parse(out, returncode, role):
    session = {"is_error": True}
    try:
        events = [json.loads(line) for line in out.splitlines() if line.strip()]
        result = read_turn(events, session, returncode, role)
    except (json.JSONDecodeError, RecursionError):
        session["result"] = "Codex returned an invalid event stream"
        return session, None
    except ValueError as error:
        session["result"] = str(error)
        return session, None
    session["is_error"] = False
    return session, result


def read_turn(events, session, returncode, role):
    if not events and returncode:
        raise ValueError(f"Codex CLI exited with status {returncode} before emitting events")
    if not all(isinstance(event, dict) and isinstance(event.get("type"), str) for event in events):
        raise ValueError("Codex returned an invalid event stream")
    if returncode or any(event["type"] == "turn.failed" for event in events):
        raise ValueError(failure_message(events, returncode))
    starts = [i for i, event in enumerate(events) if event["type"] == "thread.started"]
    turns = [i for i, event in enumerate(events) if event["type"] == "turn.started"]
    ends = [i for i, event in enumerate(events) if event["type"] == "turn.completed"]
    if len(starts) != 1 or len(turns) != 1 or len(ends) != 1 or not starts[0] < turns[0] < ends[0]:
        raise ValueError("Codex did not produce a complete thread and turn completion event")
    try:
        session["session_id"] = str(uuid.UUID(events[starts[0]]["thread_id"]))
    except (AttributeError, KeyError, TypeError, ValueError):
        raise ValueError("Codex did not return a valid thread ID") from None
    session["usage"] = usage_of(events[ends[0]])
    session["num_turns"] = 1
    messages = [event["item"].get("text") for event in events[turns[0] + 1:ends[0]] if event["type"] == "item.completed"
                and isinstance(event.get("item"), dict) and event["item"].get("type") == "agent_message"]
    return role_result(role, messages[-1] if messages else None)


def failure_message(events, returncode):
    for event in reversed(events):
        if event["type"] not in ("turn.failed", "error"):
            continue
        error = event.get("error") if event["type"] == "turn.failed" else event
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            message = error["message"].lower()
            reset = RESET.search(error["message"])
            if "usage limit" in message and reset:
                return "Codex: Usage limit, try again at " + reset.group(1)
            for phrase in ("service unavailable", "rate limit", "usage limit", "authentication"):
                if phrase in message:
                    return "Codex: " + phrase.capitalize()
    return f"Codex CLI did not complete successfully (exit {returncode})"

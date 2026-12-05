#!/usr/bin/env python3
"""migrate_english.py <project>: convert one agentic-run project from the German identifiers to the English ones.

In place and idempotent. It converts
  - ticket headers: keys only, values stay,
  - each ticket's Result section: the status word of the result line and the word gestundet in criterion lines,
  - the contract .claude/agentic-run.json: keys and the checklist value kern,
  - the run files under .agentic-run/<ID>/ (and .agentic-run/proofs/): file names, JSON keys, status values;
    wt/ and locks/ stay as they are,
  - the header texts of leftovers.md, the owner inbox and agent-decisions.md where they name a renamed identifier.
It refuses to run when the working tree of the project is dirty, and prints what it changed per kind.
"""
import glob
import json
import os
import re
import subprocess
import sys

HEADER = {"titel": "title", "meilenstein": "milestone", "aufwand": "effort", "weitere": "other_repos", "modus": "mode",
          "beleg": "check", "beleg_e2e": "proof", "ressourcen": "resources"}
STATUS = {"offen": "open", "in-arbeit": "in-progress", "geprueft": "checked", "erledigt": "done",
          "blockiert": "blocked", "fehlgeschlagen": "failed", "wartet-auf-owner": "waiting-for-owner"}
CONTRACT = {"entscheidungen": "decisions", "pfad": "path", "pruefen": "check", "checkliste": "checklist",
            "checklisten": "checklists", "werkzeuge": "tools", "dienste": "services", "warten": "wait",
            "hauptzweig": "main_branch", "rechte": "permissions", "verboten": "forbidden",
            "e2e_vorbereitung": "proof_setup", "ressourcen_befehle": "resource_commands", "regeln": "rules"}
FLAGS = {"--meilenstein": "--milestone", "--anzahl": "--count", "--frei": "--free", "--modell": "--model",
         "--kein-merge": "--no-merge", "--notiz": "--note", "--nur": "--only", "--erzwingen": "--force",
         "--selbsttest": "--selftest"}
FILES = {"akzeptanz": "acceptance", "ergebnis": "result", "stand": "state"}
RUN_FILE = re.compile(r"(akzeptanz|ergebnis)((?:-r\d+)?\.json)$|(stand)(\.md)$")  # akzeptanz-r2.json, stand.md, ...
# Per kind of run file: key renames at any depth, and value renames under a (new) key.
RUN = {
    "status": ({"datum": "date", "modell": "model", "runden": "rounds", "notiz": "note", "laeufe": "runs",
                "minuten": "minutes", "beleg": "proof", "ergebnis": "result"}, {"status": STATUS}),
    "acceptance": ({"kriterien": "criteria", "bestanden": "passed", "beleg": "evidence", "umgebung": "environment"},
                   {"evidence": {"gestundet": "deferred"}}),
    "result": ({"kurz": "summary", "altlasten": "leftovers", "entscheidungen": "decisions"},
               {"status": {"bereit": "ready", "blockiert": "blocked"}}),
    "review": ({"befunde": "findings", "runde": "round", "behoben": "fixed", "zurueckgezogen": "withdrawn",
                "schwere": "severity", "datei": "file", "zeile": "line", "meldung": "message",
                "szenario": "scenario", "vorschlag": "suggestion"}, {}),
    "sessions": ({"rolle": "role", "runde": "round", "modell": "model", "ende": "end", "fehler": "error",
                  "meldung": "message"}, {"role": {"akzeptanz": "acceptance"}}),
}


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def rename(data, keys, values=None):
    """Copy of data with renamed keys at any depth (sha maps repo names and stays) and renamed values."""
    values = values or {}
    if isinstance(data, list):
        return [rename(x, keys, values) for x in data]
    if not isinstance(data, dict):
        return data
    out = {}
    for k, v in data.items():
        new = keys[k] if k in keys and keys[k] not in data else k
        v = v if new == "sha" else rename(v, keys, values)
        out[new] = values.get(new, {}).get(v, v) if isinstance(v, str) else v
    return out


def migrate_contract(path, counts):
    text = read(path)
    new = text
    for old, to in CONTRACT.items():
        new, n = re.subn(r'"%s"(\s*:)' % re.escape(old), r'"%s"\1' % to, new)
        counts["contract keys"] += n
    new, n = re.subn(r'("checklist"\s*:\s*)"kern"', r'\1"core"', new)
    counts["contract checklist values"] += n
    if json.loads(new) != rename(json.loads(text), CONTRACT, {"checklist": {"kern": "core"}}):
        sys.exit("ERROR: %s cannot be converted line by line; nothing was changed" % path)
    if new != text:
        write(path, new)
    return json.loads(new)


def migrate_ticket(path, counts):
    text = read(path)
    head = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not head:
        return
    lines, keys = [], 0
    for line in head.group(1).split("\n"):
        m = re.match(r"(\s*)([^:]*?)(\s*:.*)$", line)
        if m and m.group(2) in HEADER:
            line, keys = m.group(1) + HEADER[m.group(2)] + m.group(3), keys + 1
        lines.append(line)
    new = text[:head.start(1)] + "\n".join(lines) + text[head.end(1):]
    res = re.search(r"\n## Result\n(.*?)(?=\n---\n\*|\Z)", new, re.S)
    if res:
        lines = []
        for line in res.group(1).split("\n"):
            m = re.match(r"(- \d{4}-\d\d-\d\d · )(\S+)( · .*)$", line)
            if m and m.group(2) in STATUS:
                line = m.group(1) + STATUS[m.group(2)] + m.group(3)
                counts["result line statuses"] += 1
            elif line.startswith("- ["):
                line, n = re.subn(r"\bgestundet\b", "deferred", line)
                counts["deferred criterion lines"] += 1 if n else 0
            lines.append(line)
        new = new[:res.start(1)] + "\n".join(lines) + new[res.end(1):]
    if keys:
        counts["ticket headers"] += 1
        counts["ticket header keys"] += keys
    if new != text:
        write(path, new)


def convert(text, kind):
    """One JSON text with the renames of its kind; the text itself when nothing in it changes."""
    if not text.strip():
        return text
    data = json.loads(text)
    done = rename(data, *RUN[kind])
    if done == data:
        return text
    return json.dumps(done, ensure_ascii=False, indent=1 if kind == "status" else None) + ("\n" if text.endswith("\n") else "")


def migrate_run_folder(folder, counts):
    for name in sorted(os.listdir(folder)):
        m = RUN_FILE.match(name)
        if m:
            target = os.path.join(folder, FILES[m.group(1) or m.group(3)] + (m.group(2) or m.group(4)))
            if os.path.exists(target):
                print("SKIPPED %s: %s exists already" % (os.path.join(folder, name), os.path.basename(target)))
                continue
            os.rename(os.path.join(folder, name), target)
            counts["run files renamed"] += 1
    for name in sorted(os.listdir(folder)):
        m = re.match(r"(status|acceptance|result|review)(-r\d+)?\.json$|(sessions)\.jsonl$", name)
        if not m:
            continue
        kind, path = m.group(1) or m.group(3), os.path.join(folder, name)
        text = read(path)
        try:
            new = "".join(convert(part, kind) for part in (text.splitlines(True) if kind == "sessions" else [text]))
        except ValueError:
            print("SKIPPED %s: not JSON" % path)
            continue
        if new != text:
            write(path, new)
            counts["run files rewritten"] += 1


def migrate_doc_header(path, counts):
    """Only the text above the first entry (## heading), and only identifiers: file names and `quoted` names."""
    text = read(path)
    cut = text.find("\n## ")
    head, rest = (text, "") if cut < 0 else (text[:cut], text[cut:])
    new = head
    for old, to in (("akzeptanz.json", "acceptance.json"), ("ergebnis.json", "result.json"), ("stand.md", "state.md")):
        new = new.replace(old, to)
    for old, to in FLAGS.items():
        new = re.sub(r"(?<![\w-])%s(?![\w-])" % old, to, new)
    for old, to in {**HEADER, **STATUS, **CONTRACT, "kern": "core"}.items():
        new = new.replace("`%s`" % old, "`%s`" % to)
    if new != head:
        write(path, new + rest)
        counts["doc headers"] += 1


def main(argv):
    if len(argv) != 1:
        sys.exit(__doc__)
    project = os.path.abspath(argv[0])
    contract = os.path.join(project, ".claude", "agentic-run.json")
    if not os.path.isfile(contract):
        sys.exit("ERROR: no contract at %s" % contract)
    r = subprocess.run(["git", "-C", project, "status", "--porcelain"], capture_output=True, text=True)
    if r.returncode != 0 or r.stdout.strip():
        sys.exit("ERROR: the working tree of %s is dirty or not a Git repo; commit or stash first" % project)
    counts = dict.fromkeys(("contract keys", "contract checklist values", "ticket headers", "ticket header keys",
                            "result line statuses", "deferred criterion lines", "run files renamed",
                            "run files rewritten", "doc headers"), 0)
    c = migrate_contract(contract, counts)
    for path in sorted(glob.glob(os.path.join(project, c["tickets"], "**", "*.md"), recursive=True)):
        migrate_ticket(path, counts)
    runs = os.path.join(project, ".agentic-run")
    for name in sorted(os.listdir(runs)) if os.path.isdir(runs) else []:
        if name not in ("wt", "locks") and os.path.isdir(os.path.join(runs, name)):
            migrate_run_folder(os.path.join(runs, name), counts)
    docs = os.path.join(project, os.path.dirname(c["decisions"]))
    for name in ("leftovers.md", os.path.basename(c["decisions"]), "agent-decisions.md"):
        if os.path.isfile(os.path.join(docs, name)):
            migrate_doc_header(os.path.join(docs, name), counts)
    for kind, n in counts.items():
        print("%-26s %d" % (kind + ":", n))
    if not any(counts.values()):
        print("Nothing to migrate.")
    return counts


if __name__ == "__main__":
    main(sys.argv[1:])

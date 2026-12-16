#!/usr/bin/env python3
"""failed_job.py <failed log> [<passing log>]: the earliest failing step of a failed GitLab job log, the line that shows it
failed, and the first line of the job's script that the passing log of the same job does not hold.

Reads the two files and nothing else. A log of a passed job, or one that does not end in a job result (cut, still running),
names no cause. Exit 0 when a failing step is named, 3 when the log names none.

The log is the raw trace of the job (`ar pipeline <project> <ID> --trace <job>`, or GET projects/:id/jobs/:id/trace), with
or without the time stamp and stream of the timestamped trace (`<time> 01E+`: stream 01, standard error, `+` continues the
line before). Sections are `section_start:<epoch>:<name>` and `section_end:<epoch>:<name>`, each ended by a carriage return,
several of them in one line too; each command of the script is a line `$ <command>`. The sections GitLab runs after a
failure (after_script, uploads on failure, the clean-up of file variables) are never the failing step. The evidence is the
last line of the failing step that reports a failure, a line of standard error first. Only lines of the script's own
commands are compared, with addresses, ids, pod suffixes and numbers but version numbers made equal, and a line without
a version number whose words before its first number the passing log holds counts as unchanged: runner, image, checkout, timing and status lines
differ between any two runs."""
import re
import sys

STAMP = re.compile(r"^\d{4}-\d\d-\d\dT[0-9:.]+Z [0-9a-f]{2}([OE])(\+?) ?")
ESCAPE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
SECTION = re.compile(r"^section_(start|end):\d+:([A-Za-z0-9_.-]+)")
COMMAND = re.compile(r"^\$ (.+)$")
FAILED = re.compile(r"^ERROR: Job failed:? ?(.*)$")
PASSED = "Job succeeded"
AFTER_FAILURE = ("after_script", "upload_artifacts_on_failure", "cleanup_file_variables")
FAILURE = re.compile(r"(?<![\w=-])(?:error|errors|failed|fails|fatal|denied|refused|not found|no such|cannot|timed out|"
                     r"timeout)(?![\w=-])", re.I)
ADDRESS = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
HEX_ID = re.compile(r"\b(?=[0-9a-f]*\d)[0-9a-f]{7,}\b")
POD_SUFFIX = re.compile(r"-[bcdfghjklmnpqrstvwxz2-9]{8,10}(?:-[bcdfghjklmnpqrstvwxz2-9]{5})?\b|-[bcdfghjklmnpqrstvwxz2-9]{5}\b")
VERSION = re.compile(r"(?<![\w.])(v\d+(?:\.\d+)*|\d+\.\d+\.\d+|(?<=version )\d+(?:\.\d+)*)(?![\w.])")
NUMBER = re.compile(VERSION.pattern + r"|\d+")


def logical_lines(text):
    """(stream, text) per line of the log, a continued line joined to the line before; stream is E for standard error."""
    found = []
    for raw in text.split("\n"):
        stamp = STAMP.match(raw)
        body = raw[stamp.end():] if stamp else raw
        if stamp and stamp.group(2) and found:
            found[-1][1] += body
        else:
            found.append([stamp.group(1) if stamp else "O", body])
    return found


def pieces(text):
    """(stream, piece) of the log: each line cut at its carriage returns, escape codes taken out."""
    for stream, line in logical_lines(text):
        for piece in line.split("\r"):
            yield stream, ESCAPE.sub("", piece).rstrip()


def steps(text):
    """The steps of a log in order, each [section, command or None, output lines as (stream, line)], and how the job
    ended: ('failed', its reason), ('passed', '') or (None, '') for a log without its end. A step begins at each section
    and at each command."""
    found, section = [], None
    for stream, line in pieces(text):
        marker = SECTION.match(line)
        if marker:
            section = marker.group(2)
            if marker.group(1) == "start":
                found.append([section, None, []])
            continue
        failed = FAILED.match(line)
        if failed:
            return found, ("failed", failed.group(1))
        if line == PASSED:
            return found, ("passed", "")
        command = COMMAND.match(line)
        if command:
            found.append([section, command.group(1), []])
        elif found and line:
            found[-1][2].append((stream, line))
    return found, (None, "")


def failing_step(found):
    """The last step before the first section GitLab runs after a failure; None when there is none."""
    before = []
    for step in found:
        if step[0] in AFTER_FAILURE:
            break
        before.append(step)
    return before[-1] if before else None


def evidence(step):
    failures = [(stream, line) for stream, line in step[2] if FAILURE.search(line)]
    chosen = [line for stream, line in failures if stream == "E"] or [line for _, line in failures]
    return chosen[-1] if chosen else step[2][-1][1] if step[2] else "none in the log"


def normalised(line):
    line = POD_SUFFIX.sub("-<pod>", HEX_ID.sub("<id>", ADDRESS.sub("<address>", line)))
    return NUMBER.sub(lambda number: number.group(1) or "#", line)


def script_lines(found, until=None):
    """(command, line) of every output line of the script's commands, up to and with the step `until`."""
    lines = []
    for step in found:
        if step[1]:
            lines += [(step[1], line) for _, line in step[2]]
        if step is until:
            break
    return lines


def words_before_a_number(line):
    """The normalised line up to its first number, id or address: a status line printed again and again (a load, a
    count of what is up) keeps these words while what follows them changes from run to run."""
    return re.split(r"[#<]", line, maxsplit=1)[0].strip()


def changed_line(found, step, passing):
    if passing is None:
        return "Changed: not shown, no passing log of the same job"
    known = {normalised(line) for _, line in script_lines(steps(passing)[0])}
    heads = set(filter(None, map(words_before_a_number, known)))
    for command, line in script_lines(found, step):
        if normalised(line) not in known and (VERSION.search(line) or words_before_a_number(normalised(line)) not in heads):
            return "Changed: %s (step $ %s, not in the passing log)" % (line, command)
    return "Changed: not shown, no line of the script differs from the passing log"


def diagnosis(failed, passing=None):
    """(lines, named): what the log shows, and True when it names a failing step."""
    found, (ended, reason) = steps(failed)
    if ended == "passed":
        return ["Job succeeded: no failing step, no cause"], False
    if ended is None:
        return ["The log does not end in a job result (incomplete trace): it shows no cause"], False
    step = failing_step(found)
    if step is None:
        return ["Job failed: %s" % reason, "Earliest failing step: not shown, the log holds no step before the failure"], False
    name = "$ %s (section %s)" % (step[1], step[0]) if step[1] else "section %s" % step[0]
    return ["Job failed: %s" % reason, "Earliest failing step: " + name, "Evidence: " + evidence(step),
            changed_line(found, step, passing)], True


def read(path):
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        return f.read()


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    lines, named = diagnosis(read(sys.argv[1]), read(sys.argv[2]) if len(sys.argv) == 3 else None)
    print("\n".join(lines))
    sys.exit(0 if named else 3)

#!/usr/bin/env python3
"""failed_job.py <failed log> [<passing log>]: the earliest failing step of a failed GitLab job log, the line that shows it
failed, and the first line of the job's script that the passing log of the same job does not hold.

Reads the two files and nothing else. A log of a passed job, or one that does not end in a job result (cut, still running),
names no cause. Exit 0 when a failing step is named, 3 when the log names none.

The log is the raw trace of the job (`ar pipeline <project> <ID> --trace <job>`, or GET projects/:id/jobs/:id/trace): lines
with or without the time stamp and stream of the timestamped trace, sections as `section_start:<epoch>:<name>` and
`section_end:<epoch>:<name>`, each command of the script as a line `$ <command>`. The sections GitLab runs after a failure
(after_script, uploads on failure, the clean-up of file variables) are never the failing step. Only lines of the script's
own commands are compared; runner, image and checkout lines differ between any two runs."""
import re
import sys

STAMP = re.compile(r"^\d{4}-\d\d-\d\dT[0-9:.]+Z [0-9a-f]{2}[OE]\+? ?")
ESCAPE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|\r")
SECTION = re.compile(r"^section_(start|end):\d+:([A-Za-z0-9_.-]+)")
COMMAND = re.compile(r"^\$ (.+)$")
FAILED = re.compile(r"^ERROR: Job failed:? ?(.*)$")
PASSED = "Job succeeded"
AFTER_FAILURE = ("after_script", "upload_artifacts_on_failure", "cleanup_file_variables")
ERROR_LINE = re.compile(r"error|fail|fatal|denied|refused|not found|no such|cannot|timed? ?out", re.I)


def steps(text):
    """The steps of a log in order, each [section, command or None, output lines], and how the job ended: ('failed', its
    reason), ('passed', '') or (None, '') for a log without its end. A step begins at each section and at each command."""
    found, section = [], None
    for raw in text.split("\n"):
        line = STAMP.sub("", raw, count=1)
        marker = SECTION.match(line)
        line = ESCAPE.sub("", line).rstrip()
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
            found[-1][2].append(line)
    return found, (None, "")


def failing_step(found):
    """The last step before the first section GitLab runs after a failure; None when there is none."""
    before = []
    for step in found:
        if step[0] in AFTER_FAILURE:
            break
        before.append(step)
    return before[-1] if before else None


def script_lines(found, until=None):
    """(command, line) of every output line of the script's commands, up to and with the step `until`."""
    lines = []
    for step in found:
        if step[1]:
            lines += [(step[1], line) for line in step[2]]
        if step is until:
            break
    return lines


def changed_line(found, step, passing):
    if passing is None:
        return "Changed: not shown, no passing log of the same job"
    known = {line for _, line in script_lines(steps(passing)[0])}
    for command, line in script_lines(found, step):
        if line not in known:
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
    evidence = next((line for line in step[2] if ERROR_LINE.search(line)), step[2][-1] if step[2] else "none in the log")
    return ["Job failed: %s" % reason, "Earliest failing step: " + name, "Evidence: " + evidence,
            changed_line(found, step, passing)], True


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    lines, named = diagnosis(read(sys.argv[1]), read(sys.argv[2]) if len(sys.argv) == 3 else None)
    print("\n".join(lines))
    sys.exit(0 if named else 3)

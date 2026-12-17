#!/usr/bin/env python3
"""PreToolUse hook for workflow sessions: refuse shell commands that match the project's "forbidden" regexes.

The patterns of the contract are off by default. There is no allow-list: what is forbidden is
forbidden for every session. The one fixed rule is the GitLab token: it may go through standard input into a
header and nowhere else (see token_misuse). A push goes through agentic-push-ticket.py, which is its own gate.

Permission deny rules proved unreliable here (a command-rewriting hook approves commands before the
rules are consulted), so the check lives in a hook, which runs in every permission mode.
What it cannot hold is under "Known limits" in the README. `echo git push` stays allowed, also with quotes: echo is no
wrapper, the words are its arguments. A heredoc line that starts with a guarded command is refused.
"""
import json
import os
import re
import shlex
import sys

from gitlab_token import KEYCHAIN_SERVICE, SECRET_SERVICE_READ, on_macos

SEGMENT = re.compile(r"\$\(|[|;&\n`]")


ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=")
KEYWORDS = {"command", "builtin", "nohup", "time", "exec", "eval", "do", "then", "else", "elif", "if", "while",
            "until", "{", "(", "!"}
WRAPPERS_WITH_OPTIONS = {"env", "xargs", "sudo", "timeout", "gtimeout", "nice", "stdbuf", "caffeinate"}


def forms(segment):
    """The segment as written, and as the command it runs: leading assignments, wrappers and shell keywords
    dropped, the program reduced to its basename, tokens joined by single spaces. So `env X=1 /usr/bin/git push`
    is held against the patterns as `git push`.

    Where the start of the command is not certain, every later token counts as a possible start: after a wrapper
    with options (an option may take a value) and in a segment that shlex cannot tokenise (an open quote)."""
    try:
        tokens, loose = shlex.split(segment), False
    except ValueError:
        tokens, loose = [t.lstrip("\"'") for t in segment.split()], True
    while tokens:
        tokens[0] = tokens[0].lstrip("(") or "("
        head = os.path.basename(tokens[0])
        if ASSIGNMENT.match(tokens[0]) or head in KEYWORDS:
            tokens = tokens[1:]
        elif head == "rtk":
            tokens = tokens[2:] if tokens[1:2] == ["proxy"] else tokens[1:]
        elif head in WRAPPERS_WITH_OPTIONS:
            tokens, loose = tokens[1:], True
            while tokens and (tokens[0].startswith("-") or ASSIGNMENT.match(tokens[0])):
                tokens = tokens[1:]
        else:
            break
    starts = range(len(tokens)) if loose else range(min(1, len(tokens)))
    return [segment] + [" ".join([os.path.basename(tokens[i])] + tokens[i + 1:]) for i in starts]


def blocked(command, forbidden):
    """The forbidden pattern that refuses the command, or None: a pattern that matches the whole command, or
    one of its segments as written or in a normalised form.

    Two variants of the command are checked and either may refuse: as received, and with line continuations
    joined (a backslash before a newline, itself not escaped). The join only adds a variant, so it can never
    remove a boundary: in `echo \\\\<newline>git push` the newline still starts a command."""
    joined = join_continuations(command)
    texts = []
    for variant in dict.fromkeys((command, joined)):
        texts += [variant] + [form for segment in SEGMENT.split(variant) for form in forms(segment.strip())]
    return next((p for p in forbidden for t in texts if re.search(p, t, re.M)), None)


TOKEN_SPLIT = re.compile(r"(\$\(|<\(|[|;&\n`])")
KEYCHAIN_CALL = re.compile(r"\bsecurity\b.*\bfind-generic-password\b.*\b%s\b" % re.escape(KEYCHAIN_SERVICE))
KEYCHAIN_PROGRAM = re.compile(r"^security\b")
SECRET_SERVICE_CLIENT = re.compile(r"secret-?tool|org\.freedesktop\.secrets|libsecret|secretstorage|\bkeyring\b|\bgdbus\b|"
                                   r"\bbusctl\b|\bdbus-send\b|DBUS_SESSION_BUS_ADDRESS|kwallet", re.I)
QUOTING = re.compile(r"[\\'\"]")
TEXT_PROGRAMS = (["grep"], ["cat"], ["git", "commit"], ["git", "log"])
SHELLS = {"bash", "sh", "zsh", "dash", "eval"}
HEADER_STAGE = ["sed", "s/^/PRIVATE-TOKEN: /"]
CURL_RESPONSE_TO_FILE = re.compile(r"\s\d?>{1,2}\s*[^\s|;&]+")
TOKEN_ARGUMENT = re.compile(r"private[-_]token", re.I)
AUTHORIZATION = re.compile(r"authorization\s*:", re.I)
TOKEN_WORD = re.compile(r"\b%s\b" % re.escape(KEYCHAIN_SERVICE))
KEY_READER_WORD = re.compile(r"\bprovider_key\b")
FILE_READERS = (["cat"], ["head"], ["tail"], ["wc"])
SECRET_STORE_PROGRAMS = ("security", "secret-tool", "secrettool")
SECRET_STORE_WORDS = re.compile(r"find-generic-password|find-internet-password|dump-keychain")
OWNER_SWITCH = re.compile(r"\bmodels\s+(?:on|off|use)\b|\bagentic-run\.local\.json\b")
SWITCH_REFUSAL = ("agentic-run: a session changes no switch or combination of the owner: no `models on|off|use` and no "
                  "write to agentic-run.local.json. Do not work around it.")
SECRET_REFUSAL = ("agentic-run: a session reads no secret of the Keychain or the Secret Service but the GitLab token in its "
                  "one form, and no key of a provider; Claude Code reads that itself (ADR-054). Do not work around it.")
CREDENTIAL_FILE = re.compile(r"(?<![\w.-])\.(?:netrc|git-credentials)\b")
URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://\S*")
HTTPS_HOST = re.compile(r"https://([A-Za-z0-9.-]+)(?::[0-9]+)?(?:[/?#]|$)")
SUBSTITUTION_PLACEHOLDER = "@"
CURL_FLAGS = set("sSfgI")
CURL_LONG_FLAGS = {"--silent", "--show-error", "--fail", "--fail-with-body", "--globoff", "--compressed"}
CURL_VALUE_OPTIONS = {"-H", "--header", "-m", "--max-time", "--connect-timeout", "--retry", "-w", "--write-out", "-o",
                      "--output", "-X", "--request", "-d", "--data", "--data-raw", "-A", "--user-agent"}
ALLOWED_TOKEN_FORM = ("agentic-run: the GitLab token may only go through standard input into a header, in the same "
                      "call: security find-generic-password -a \"$USER\" -s GITLAB_TOKEN -w | sed 's/^/PRIVATE-TOKEN: /' "
                      "| curl -sf --max-time 30 -H @- \"https://<gitlab host>/<path>\"; on Linux the call starts with "
                      "secret-tool lookup service GITLAB_TOKEN instead. Not into a variable, a file, "
                      "an argument or the output; curl takes no proxy, config, resolve or trace option and only the "
                      "GitLab host of the installation (a polling loop puts that whole pipe inside its loop). "
                      "Do not work around it.")


def join_continuations(command):
    return re.sub(r"(?<!\\)((?:\\\\)*)\\\r?\n", r"\1 ", command)


def words(segment):
    """The tokens of a segment, quotes dropped; the segment of an open quote loosely, its quote characters removed."""
    try:
        return shlex.split(segment)
    except ValueError:
        return [t.strip("\"'") for t in segment.split()]


def program_of(segment):
    """The segment as the command it runs, `rtk` dropped: no other wrapper, assignment or keyword hides what stands first."""
    tokens = words(segment)
    if tokens[:1] == ["rtk"]:
        tokens = tokens[2:] if tokens[1:2] == ["proxy"] else tokens[1:]
    return [os.path.basename(tokens[0])] + tokens[1:] if tokens else []


def curl_value_reads_stdin(option, value, is_header):
    """True when the value makes curl read the pipe a second time: `@-` or a device or proc path of standard input for any
    option but the one header, and any `@file` for the write-out format, which prints it to the session log."""
    if option in ("-w", "--write-out") and value.startswith("@"):
        return True
    return value.startswith(("@/dev/", "@/proc/")) or (value == "@-" and not is_header)


def curl_takes_the_token_only_to(tokens, hosts):
    """True when `tokens` is a curl call with `-H @-`, only plain options and one https URL on a GitLab host."""
    urls, stdin_header, index = [], False, 1
    while index < len(tokens):
        token = tokens[index]
        if token in CURL_VALUE_OPTIONS and index + 1 < len(tokens):
            is_header = token in ("-H", "--header")
            if curl_value_reads_stdin(token, tokens[index + 1], is_header):
                return False
            stdin_header = stdin_header or (is_header and tokens[index + 1] == "@-")
            index += 2
        elif re.fullmatch(r"-[A-Za-z]+", token) and set(token[1:]) <= CURL_FLAGS or token in CURL_LONG_FLAGS:
            index += 1
        elif token.startswith("-") or not token:
            return False
        else:
            urls.append(token)
            index += 1
    host = HTTPS_HOST.match(urls[0]) if len(urls) == 1 and len(URL.findall(urls[0])) == 1 else None
    return stdin_header and host is not None and host.group(1) in hosts


REV_PARSE_SUBSTITUTION = re.compile(r"git\s+rev-parse\s+(?:HEAD|[0-9a-f]{7,40})\)([^\s\"'`$()<>\\]*\"?\s*)")


def rest_of_rev_parse(segment):
    """What follows the closing bracket of `$(git rev-parse HEAD)` in its segment (the rest of the word the substitution
    stands in), or None when the segment is anything else. Only HEAD or a hex revision: any other name is printed back
    by git as a word of its own, a host for curl."""
    match = REV_PARSE_SUBSTITUTION.fullmatch(segment)
    return match.group(1) if match else None


def only_git_substitutions_follow(segments, delimiters, curl_index):
    """True when every substitution opened in or after the curl stage is `$(git rev-parse HEAD)` closed in its own
    segment: a substitution inherits the pipe as standard input, and git commands such as `stripspace`, `column`
    or `-c alias.x=!cat` print it back into an argument of curl."""
    for index in range(curl_index, len(delimiters)):
        if delimiters[index] in ("`", "<(") or delimiters[index] == "$(" and rest_of_rev_parse(segments[index + 1]) is None:
            return False
    return True


def curl_call(segments, delimiters, index):
    """The curl stage as one text: its segment, then for each substitution that follows directly a placeholder and the
    rest of the word, so that every word of the call, also one after a substitution, is held to the options and the URL."""
    call = CURL_RESPONSE_TO_FILE.sub("", segments[index])
    while delimiters[index:index + 1] == ["$("] and rest_of_rev_parse(segments[index + 1]) is not None:
        call += SUBSTITUTION_PLACEHOLDER + rest_of_rev_parse(segments[index + 1])
        index += 1
    return call


def quotes_are_closed(call):
    """False when a quote of the curl stage is still open where the stage ends: the delimiter that split it stood inside
    the quote, and the shell reads the words after it as more words of curl that no check has seen."""
    try:
        shlex.split(call)
    except ValueError:
        return False
    return True


def token_reaches_curl_by_stdin(segments, delimiters, start, hosts):
    """True when the token of the Keychain call in segments[start] flows only through sed into `curl -H @-`."""
    if re.search(r"[<>]", re.sub(r"\d?>\s*/dev/null", "", segments[start])):
        return False
    for index in range(start, len(segments) - 1):
        if delimiters[index] != "|":
            return False
        stage = program_of(segments[index + 1])
        if stage[:1] == ["curl"]:
            call = curl_call(segments, delimiters, index + 1)
            return (quotes_are_closed(call) and curl_takes_the_token_only_to(program_of(call), hosts)
                    and only_git_substitutions_follow(segments, delimiters, index + 1))
        if stage != HEADER_STAGE:
            return False
    return False


def keychain_call_prints_only_to_stdout(program):
    """True when the words are `security find-generic-password` with `-a <value>`, `-s GITLAB_TOKEN` and `-w` and no
    other option: `-g` would print the token to standard error, a keychain path would read another store. Of the
    Secret Service only the lookup of GITLAB_TOKEN."""
    if program == SECRET_SERVICE_READ:
        return True
    rest, options = program[2:], []
    while rest:
        if rest[0] in ("-a", "-s") and len(rest) > 1 and not rest[1].startswith("-"):
            options.append((rest[0], rest[1] == KEYCHAIN_SERVICE if rest[0] == "-s" else True))
            rest = rest[2:]
        elif rest[0] == "-w":
            options.append(("-w", True))
            rest = rest[1:]
        else:
            return False
    return program[1:2] == ["find-generic-password"] and sorted(options) == [("-a", True), ("-s", True), ("-w", True)]


def keychain_call_in(segment):
    """True when any unquoted word of the segment can start the Keychain call, whatever wrapper stands before it.
    A quoted mention stays one word and is no call. A client of the Secret Service counts as the program of the segment
    only; behind a wrapper names_secret_service finds it."""
    tokens = words(segment)
    return program_of(segment)[:1] == SECRET_SERVICE_READ[:1] or any(
        KEYCHAIN_PROGRAM.match(call) and KEYCHAIN_CALL.search(call) for call in (" ".join([os.path.basename(t.lstrip("({"))] + tokens[i + 1:]) for i, t in enumerate(tokens)))


def mentions_only(program):
    """True for a program that only searches or shows text, or records a message: a word it holds is no call."""
    return any(program[:len(start)] == start for start in TEXT_PROGRAMS)


def names_secret_service(segment):
    """How often the segment names a client of the Secret Service, quotes dropped; a search, a listing of a file and a
    commit message only hold the word."""
    if mentions_only(program_of(segment)):
        return 0
    return len(SECRET_SERVICE_CLIENT.findall(QUOTING.sub("", segment)))


def token_misuse(command, hosts=("gitlab.com",)):
    """True when the command puts the GitLab token anywhere but standard input: a Keychain call for GITLAB_TOKEN
    that is not the program of its segment (no prefix, since a prefix may keep the output) or whose output is not piped
    through sed straight into `curl -H @-` with only plain options and a GitLab host,
    so a variable, a file, an argument, the output of the call, a shell that runs it from a string, or a curl that
    carries a private token in its own arguments. Both variants of the command are held against it, as in blocked()."""
    for variant in dict.fromkeys((command, join_continuations(command))):
        parts = TOKEN_SPLIT.split(variant)
        segments, delimiters = parts[0::2], parts[1::2]
        if not on_macos() and any(names_secret_service(segment) > (program_of(segment) == SECRET_SERVICE_READ)
                                  for segment in segments):
            return True
        for index, segment in enumerate(segments):
            program = program_of(segment)
            text = " ".join(program)
            if keychain_call_in(segment):
                plain = keychain_call_prints_only_to_stdout(program_of(re.sub(r"\d?>\s*/dev/null", "", segment)))
                if program[:1] not in (["security"], ["secret-tool"]) or not plain or not token_reaches_curl_by_stdin(segments, delimiters, index, hosts):
                    return True
            elif program[:1] and program[0] in SHELLS and KEYCHAIN_CALL.search(text):
                return True
            elif program[:1] in (["curl"], ["wget"]) and TOKEN_ARGUMENT.search(segment):
                return True
    return False


def secret_misuse(command):
    """True when a segment of the command, as written or with its continuations joined, names the key reader of the
    providers, by its file or as a module, or runs `security` or `secret-tool`, or holds a word of a Keychain read
    anywhere, in any call but the lookup of the GitLab token that token_misuse judges. A search, a listing and a commit message only hold the words. Claude Code runs the
    reader as apiKeyHelper itself, outside the Bash tool, so no hook sees that call. Text matching, as everywhere in the
    guard: it stops accidents, not a determined session."""
    for variant in dict.fromkeys((command, join_continuations(command))):
        for segment in TOKEN_SPLIT.split(variant)[0::2]:
            program = program_of(re.sub(r"\d?>\s*/dev/null", "", segment))
            if mentions_only(program) or program[:1] in FILE_READERS:
                continue
            starts = {form.split()[0] for form in forms(segment.strip())[1:] if form.split()}
            gitlab = program[:1] in (["security"], ["secret-tool"]) and keychain_call_prints_only_to_stdout(program)
            store = starts & set(SECRET_STORE_PROGRAMS) or SECRET_STORE_WORDS.search(segment)
            if KEY_READER_WORD.search(segment) or store and not gitlab:
                return True
    return False


def switch_misuse(command):
    """True when a segment of the command, not a search, a listing or a commit message, switches a provider or model
    (`models on|off|use`) or names the owner's local file. Text matching: it stops accidents."""
    return any(OWNER_SWITCH.search(segment) and not mentions_only(program_of(segment))
               for variant in dict.fromkeys((command, join_continuations(command)))
               for segment in TOKEN_SPLIT.split(variant)[0::2])


GIT_START = r"(?:^\s*|[|;&(`\n]\s*|\brtk\s+(?:proxy\s+)?|\bsudo\s+)git\b(?:\s+-[cC]\s+\S+|\s+--\S+)*\s+"
QA_GIT = [GIT_START + r"(?:commit|push|checkout|switch|reset|merge|rebase)\b",
          GIT_START + r"branch\b(?:\s+-[a-zA-Z]*[dDmMcCfu]|\s+--(?:delete|move|copy|force|set-upstream-to|unset-upstream)\b"
          r"|\s+(?:-\S+\s+)*[^-\s;&|)`])",
          GIT_START + r"tag\b(?!(?:\s+(?:-l|--list))?\s*(?:$|[;&|)`]))"]
QA_BROWSER_PREFIX = "mcp__browser__browser_"
QA_BUILTIN_TOOLS = ("Read", "Grep", "Glob", "Write", "ToolSearch")
QA_BROWSER_TOOLS = ("click", "console_messages", "emulate_media", "evaluate", "fill_form", "find", "handle_dialog", "hover", "navigate",
                    "navigate_back", "network_request", "network_requests", "press_key", "resize", "select_option", "snapshot",
                    "take_screenshot", "type", "wait_for", "tabs")
QA_TOOLS = QA_BUILTIN_TOOLS + tuple(QA_BROWSER_PREFIX + name for name in QA_BROWSER_TOOLS)
QA_REFUSED_TOOLS = ("Bash", "WebFetch", "WebSearch", "Agent", "Task", "Edit", "MultiEdit", "NotebookEdit", "Skill") + tuple(
    QA_BROWSER_PREFIX + name for name in ("run_code_unsafe", "file_upload", "drop", "drag", "close"))
QA_FILE_PATTERN = re.compile(r"(?!/)(?!.*\.\.)[\w.*?/-]*", re.ASCII)


def qa_git_refusal(command):
    """Why a command changes a repo or a ref (the git rule of a QA session), or None. Text matching like the other patterns of
    the guard, not a sandbox: a command built from a string is not seen."""
    if blocked(command, QA_GIT):
        return "a QA session changes no repo and no ref: no git commit, push, checkout, switch, reset, merge, rebase, tag or branch with a name"
    return None


def inside(folder, path):
    """True when the path, resolved from the folder, links followed, lies in it. A path that starts with ~ is none."""
    return not path.startswith("~") and os.path.commonpath([folder, os.path.realpath(os.path.join(folder, path))]) == folder


def qa_refusal(tool, tool_input, command, environ=os.environ):
    """Why a call of a session of the role `qa` is refused, or None. Deny by default: only the tools of QA_TOOLS. Its files stay
    in its own run folder (Read, Grep, Glob and Write alike, so no code, ticket or credential is readable); the folder of the
    script, where the browser calls are counted, is outside it; no git command changes a repo or a ref; the browser tool stops at
    the ceiling of actions."""
    folder = os.path.realpath(environ["AGENTIC_RUN_QA_DIR"])
    control = os.path.realpath(environ["AGENTIC_RUN_QA_CONTROL"])
    if refusal := qa_git_refusal(command):
        return refusal
    if tool not in QA_TOOLS:
        return "%s is not on the list of tools of a QA session" % tool
    if tool == "Write" and not inside(folder, tool_input["file_path"]):
        return "a QA session writes only inside %s" % folder
    if tool == "Read" and not inside(folder, tool_input["file_path"]):
        return "a QA session reads only inside %s" % folder
    searched = {"Glob": "pattern", "Grep": "glob"}
    if tool in searched and not (inside(folder, tool_input.get("path", "")) and QA_FILE_PATTERN.fullmatch(tool_input.get(searched[tool], ""))):
        return "a QA session reads only inside %s, with a relative file pattern of letters, digits and _ . * ? / -" % folder
    if tool.startswith(QA_BROWSER_PREFIX):
        log = os.path.join(control, "actions.jsonl")
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"tool": tool}) + "\n")
        with open(log, encoding="utf-8") as f:
            if len(f.readlines()) > int(environ["AGENTIC_RUN_QA_ACTIONS"]):
                return "the budget of browser actions is spent: write qa.json now and stop"
    return None


def reads_owner_credential(command):
    """True when a segment of the command, as written or with its wrappers dropped, calls a secret store of the owner (the
    Keychain, a client of the Secret Service), the login of glab or of git, a credential file, names the GitLab token as
    a word, or hands curl a private token or an authorization header. A literal scan of both variants of the command, as
    token_misuse holds them: it runs nothing and cannot see what a program it calls reads."""
    for variant in dict.fromkeys((command, join_continuations(command))):
        for segment in TOKEN_SPLIT.split(variant)[0::2]:
            if any(segment_reads_credential(segment, program_of(form)) for form in forms(segment.strip()) if form):
                return True
    return False


def segment_reads_credential(segment, program):
    if program[:1] in (["security"], ["secret-tool"]) or program[:2] in (["glab", "auth"], ["git", "credential"]):
        return True
    if program[:1] in (["curl"], ["wget"]) and (TOKEN_ARGUMENT.search(segment) or AUTHORIZATION.search(segment)):
        return True
    if mentions_only(program):
        return bool(CREDENTIAL_FILE.search(segment))
    return bool(names_secret_service(segment) or TOKEN_WORD.search(segment) or CREDENTIAL_FILE.search(segment))


def main():
    """Input, a list or a pattern that cannot be read refuses the command: an unchecked one must not run."""
    try:
        data = json.load(sys.stdin)
        command = data.get("tool_input", {}).get("command", "")
        hit = blocked(command, json.loads(os.environ.get("AGENTIC_RUN_FORBIDDEN", "[]")))
        misuse = token_misuse(command, json.loads(os.environ.get("AGENTIC_RUN_GITLAB_HOSTS", '["gitlab.com"]')))
        secret_read = secret_misuse(command)
        switched = switch_misuse(command)
        refusal = qa_refusal(data.get("tool_name", ""), data["tool_input"], command) if os.environ.get("AGENTIC_RUN_SESSION") == "qa" else None
    except Exception as e:
        print("agentic-run: the guard could not check this command (%s: %s). Refused; report blocked if it stays."
              % (type(e).__name__, e), file=sys.stderr)
        sys.exit(2)
    if misuse:
        print(ALLOWED_TOKEN_FORM, file=sys.stderr)
        sys.exit(2)
    if secret_read:
        print(SECRET_REFUSAL, file=sys.stderr)
        sys.exit(2)
    if switched:
        print(SWITCH_REFUSAL, file=sys.stderr)
        sys.exit(2)
    if hit:
        print("agentic-run: command forbidden (pattern %s). Do not work around it. If the step is needed, "
              "report blocked." % hit, file=sys.stderr)
        sys.exit(2)
    if refusal:
        print("agentic-run: " + refusal + ". Do not work around it.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        push = [r"\bgit\b[^|;&\n]*\bpush\b"]
        assert blocked("git push", push) and blocked("rtk git -C x push origin main", push)
        assert not blocked("git status && echo push", push) and not blocked("git push", [])
        assert blocked("terraform apply -auto-approve", [r"\bterraform\b[^|;&\n]*\bapply\b"])
        assert blocked("echo a\ngit push", [r"^git push"]) and not blocked("echo git push", [r"^git push"])
        key = "security find-generic-password -a \"$USER\" -s GITLAB_TOKEN -w"
        assert not token_misuse("%s | sed 's/^/PRIVATE-TOKEN: /' | curl -sf -H @- https://gitlab.com/x" % key)
        assert token_misuse("T=$(%s)" % key) and token_misuse("%s > /tmp/t" % key) and token_misuse(key)
        defaults = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "agentic-run.defaults.json")
        if os.path.isfile(defaults):
            with open(defaults, encoding="utf-8") as f:
                default = json.load(f)["forbidden"]
            for cmd in ("git push", "  git push", "echo a\ngit push", "echo a\n\tgit push", "echo $(git push)",
                        "echo `git push`", "true && git push", "false || git push", "true;git push", "(git push)",
                        "sudo git push", "rtk proxy git push", "a | gcloud auth list", "x=$(terraform -chdir=e apply)"):
                assert blocked(cmd, default), cmd
            guarded = ("git push origin main", "gcloud auth list", "terraform apply -auto-approve",
                       "kubectl --context prod get pods")
            for bypass in ("env %s", "env -i FOO=1 %s", "VAR=x %s", "A=1 B=2 %s", "command %s", "builtin %s",
                           "nohup %s", "time %s", "exec %s", "eval %s", "echo x | xargs %s", "xargs -n 1 %s",
                           "sudo -u root %s", "sudo --user root %s", "rtk %s", "rtk proxy %s", "/usr/bin/%s",
                           "./bin/%s", "for i in 1 2; do %s; done", "if true; then %s; fi",
                           "if false; then true; else %s; fi", "while %s; do true; done", "{ %s; }", "( %s )",
                           "! %s", "true && nohup env X=1 /opt/bin/%s", "sudo -u root env X=1 %s"):
                for cmd in guarded:
                    assert blocked(bypass % cmd, default), bypass % cmd
            for cmd in ("git \\\npush", "git \\\n push", "git -C x \\\r\n  push origin main", "git -C x push",
                        "env git push", "echo \\\\\ngit push", "echo \\\\\\\\\n  git push", "echo '\\'\ngit push",
                        "true && git \\\n push \\\n origin main"):
                assert blocked(cmd, default), repr(cmd)
            for cmd in ("echo a \\\n b", "echo '\\\\'\ngit status", "git commit \\\n -m x", "echo \\\\\ngit status"):
                assert not blocked(cmd, default), repr(cmd)
            wrapper = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agentic-push-ticket.py")
            for path in ("/p/.agentic-run/wt/BE-3/shop-gitops", "wt/git", "../git-push"):
                assert not blocked("python3 %s %s" % (wrapper, path), default), path
            assert blocked("python3 %s wt/app && git push" % wrapper, default)
            assert blocked("bash -c \"git push; echo done\"", default)
            for cmd in ("git status", "echo git push", "echo \"git push\"", "git log --grep push", "terraform plan",
                        "cat gcloud.md", "env FOO=1 git status", "sudo -u root ls", "time make check",
                        "find . -name '*.tf' | xargs grep -l terraform", "kubectl --context k3d-shop get pods",
                        "git commit -m \"A-1: guard added; pushes are refused\"",
                        "git commit -m \"$(cat <<'EOF'\nA-1: refuse git push\n\nBody & more.\nEOF\n)\""):
                assert not blocked(cmd, default), cmd
            assert blocked("git commit -m \"$(cat <<'EOF'\ngit push is refused\nEOF\n)\"", default)
        span = r"x ; y"
        assert blocked("true && x ; y", [span]) == span and not blocked("x && y", [span])
        print("guard ok")
    else:
        main()

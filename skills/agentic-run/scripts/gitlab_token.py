"""The GitLab token of the sessions: the one name of its entry in the secret store of the system and the one way to read and write it.
The keys of the providers with an address are read the same way, each from the entry its provider names; run as a script with
that name, it prints the key, as Claude Code's `apiKeyHelper` takes it (ADR-054).

macOS keeps it in the Keychain (`security`), Linux in the Secret Service (`secret-tool`). The token goes through standard
input or output only, never into an argument."""
import getpass
import shutil
import subprocess
import sys

KEYCHAIN_SERVICE = "GITLAB_TOKEN"
KEYCHAIN_READ = ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-w"]
SECRET_SERVICE_READ = ["secret-tool", "lookup", "service", KEYCHAIN_SERVICE]
SECRET_SERVICE_WRITE = ["secret-tool", "store", "--label=" + KEYCHAIN_SERVICE, "service", KEYCHAIN_SERVICE]


def on_macos():
    return shutil.which("security") is not None


def read_token(entry=KEYCHAIN_SERVICE):
    """The secret of the entry, or '' when it cannot be read."""
    if not on_macos() and not shutil.which("secret-tool"):
        return ""
    command = KEYCHAIN_READ[:3] + [entry, "-w"] if on_macos() else SECRET_SERVICE_READ[:3] + [entry]
    r = subprocess.run(command, capture_output=True, text=True, timeout=30)
    return r.stdout.strip() if r.returncode == 0 else ""


def write_token(new):
    """True when the store took the token and gives it back."""
    command, given = (["security", "-i"], "add-generic-password -U -a \"%s\" -s %s -w %s\n" % (
        getpass.getuser(), KEYCHAIN_SERVICE, new)) if on_macos() else (SECRET_SERVICE_WRITE, new)
    written = subprocess.run(command, input=given, capture_output=True, text=True, timeout=30)
    return written.returncode == 0 and read_token() == new


if __name__ == "__main__":
    key = read_token(sys.argv[1])
    if not key:
        sys.exit("no secret in the entry %s" % sys.argv[1])
    print(key)

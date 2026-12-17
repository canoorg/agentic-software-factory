"""The GitLab token of the sessions: the one name of its entry in the secret store of the system and the one way to read and write it.
provider_key.py reads the keys of the providers with an address through read_token.

macOS keeps it in the Keychain (`security`), Linux in the Secret Service (`secret-tool`). The token goes through standard
input or output only, never into an argument."""
import getpass
import shutil
import subprocess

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


def entry_exists(entry):
    """Whether the Keychain holds the entry, asked without its secret; None on Linux, where secret-tool cannot tell
    without printing the secret."""
    if not on_macos():
        return None
    return subprocess.run(KEYCHAIN_READ[:3] + [entry], capture_output=True, timeout=30).returncode == 0


def write_token(new):
    """True when the store took the token and gives it back."""
    command, given = (["security", "-i"], "add-generic-password -U -a \"%s\" -s %s -w %s\n" % (
        getpass.getuser(), KEYCHAIN_SERVICE, new)) if on_macos() else (SECRET_SERVICE_WRITE, new)
    written = subprocess.run(command, input=given, capture_output=True, text=True, timeout=30)
    return written.returncode == 0 and read_token() == new


"""The GitLab token of the sessions: the one name of its entry in the secret store of the system and the one way to read and write it.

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


def read_token():
    """The token, or '' when the entry cannot be read."""
    if not on_macos() and not shutil.which("secret-tool"):
        return ""
    r = subprocess.run(KEYCHAIN_READ if on_macos() else SECRET_SERVICE_READ, capture_output=True, text=True, timeout=30)
    return r.stdout.strip() if r.returncode == 0 else ""


def write_token(new):
    """True when the store took the token and gives it back."""
    command, given = (["security", "-i"], "add-generic-password -U -a \"%s\" -s %s -w %s\n" % (
        getpass.getuser(), KEYCHAIN_SERVICE, new)) if on_macos() else (SECRET_SERVICE_WRITE, new)
    written = subprocess.run(command, input=given, capture_output=True, text=True, timeout=30)
    return written.returncode == 0 and read_token() == new

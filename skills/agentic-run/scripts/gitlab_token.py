"""The GitLab token of the sessions: the one name of its Keychain entry and the one way to read it."""
import subprocess

KEYCHAIN_SERVICE = "GITLAB_TOKEN"


def read_token():
    """The token from the Keychain, or '' when the entry cannot be read. It goes on standard input, never into an argument."""
    r = subprocess.run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-w"],
                       capture_output=True, text=True, timeout=30)
    return r.stdout.strip() if r.returncode == 0 else ""

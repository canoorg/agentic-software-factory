"""The key of a provider with an address, as Claude Code's `apiKeyHelper` takes it (ADR-054). Run with the name of a provider,
it prints the secret of the entry that provider names as its `key` in the installation this file belongs to: its defaults
file and the local file beside it. It prints nothing for the GitLab token and nothing for an entry two providers name."""
import json
import os
import sys

from gitlab_token import KEYCHAIN_SERVICE, read_token

INSTALLATION = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
FILES = ("agentic-run.defaults.json", "agentic-run.local.json")


def installed_providers():
    """The providers of the installation by name, a name of the local file over the same name of the defaults file."""
    providers = {}
    for name in FILES:
        path = os.path.join(INSTALLATION, name)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                providers.update(json.load(f).get("providers", {}))
    return providers


def provider_keys():
    """The entries the providers of the installation name as their key."""
    return sorted({entry["key"] for entry in installed_providers().values()
                   if isinstance(entry, dict) and isinstance(entry.get("key"), str)})


def key_problem(providers, name):
    """Why the key of the provider may not be read, '' when it may."""
    key = providers.get(name, {}).get("key") if isinstance(providers.get(name), dict) else None
    if not isinstance(key, str) or not key:
        return "provider '%s' names no key" % name
    if key == KEYCHAIN_SERVICE:
        return "provider '%s' names the GitLab token as its key" % name
    shared = sorted(other for other, entry in providers.items()
                    if other != name and isinstance(entry, dict) and entry.get("key") == key)
    return "provider '%s' names the key of provider %s" % (name, shared[0]) if shared else ""


if __name__ == "__main__":
    providers = installed_providers()
    problem = key_problem(providers, sys.argv[1])
    key = "" if problem else read_token(providers[sys.argv[1]]["key"])
    if not key:
        sys.exit(problem or "no secret in the entry %s" % providers[sys.argv[1]]["key"])
    print(key)

#!/usr/bin/env python3
"""Runs every suite of the Factory at once, spread over parallel processes. Run: python3 run_tests.py

A class with setUpClass stays in one process, the tests of every other class are dealt out one by one. The output of a
process with a failure is printed without its passed tests, so every failure is named; the exit is 1 when any process
failed. Every skipped test or class is printed with its reason and counted in the last line."""
import concurrent.futures
import os
import re
import subprocess
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SUITES = sorted(name[:-3] for name in os.listdir(HERE) if name.startswith("test_") and name.endswith(".py"))


def tests(suite):
    for case in suite:
        if isinstance(case, unittest.TestSuite):
            yield from tests(case)
        else:
            yield case


def units():
    """Lists of test ids, each run by one process in the order given."""
    sys.path.insert(0, HERE)
    grouped = {}
    for case in tests(unittest.defaultTestLoader.loadTestsFromNames(SUITES)):
        cls = type(case)
        whole = "setUpClass" in cls.__dict__
        grouped.setdefault(cls.__module__ + "." + cls.__qualname__ if whole else case.id(), []).append(case.id())
    return list(grouped.values())


def shards(count):
    dealt = [[] for _ in range(count)]
    for index, unit in enumerate(units()):
        dealt[index % count] += unit
    return [ids for ids in dealt if ids]


def run(ids):
    return subprocess.run([sys.executable, "-B", "-m", "unittest", "-v", *ids], cwd=HERE, capture_output=True, text=True)


def main():
    started = time.monotonic()
    parts = shards(min(8, os.cpu_count() or 1))
    with concurrent.futures.ThreadPoolExecutor(len(parts)) as pool:
        done = list(pool.map(run, parts))
    failed = [r for r in done if r.returncode]
    for r in failed:
        print(r.stdout + re.sub(r"(?m)^.* \.\.\. ok\n", "", r.stderr))
    skipped = [reason for r in done for reason in re.findall(r"(?m)\bskipped (['\"].*['\"])$", r.stderr)]
    for reason in skipped:
        print("skipped: " + reason)
    print("%d tests in %d processes, %.0f s, %d skipped, %s" % (
        sum(map(len, parts)), len(parts), time.monotonic() - started, len(skipped),
        "FAILED in %d of them" % len(failed) if failed else "OK"))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()

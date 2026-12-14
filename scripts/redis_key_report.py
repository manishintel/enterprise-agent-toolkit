#!/usr/bin/env python3
"""Print how many keys each prefix has in the shared Redis (small helper for operators).

Authentication: set REDIS_PASSWORD (and REDIS_USERNAME for an ACL user, such as
"admin" in the Docker deployment). The password is passed to redis-cli through
REDISCLI_AUTH, never on the command line.
"""
import os
import re
import subprocess
import sys


def glob_escape(text):
    # Redis --pattern is a glob; escape its special characters so the prefix is literal.
    return re.sub(r"([\\*?\[\]^])", r"\\\1", text)


def count_keys(prefix):
    # Count keys that start with the prefix.
    cmd = ["redis-cli"]
    env = os.environ.copy()
    password = os.environ.get("REDIS_PASSWORD")
    if password:
        env["REDISCLI_AUTH"] = password
        username = os.environ.get("REDIS_USERNAME")
        if username:
            cmd += ["--user", username]
    # --no-raw makes redis-cli quote and escape each key, so a key that contains
    # a newline is still printed on one line and counted once.
    cmd += ["--no-raw", "--scan", "--pattern", glob_escape(prefix) + "*"]
    result = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(f"redis-cli failed for prefix {prefix!r}: {result.stderr.strip()}")
    return len(result.stdout.splitlines())


def main():
    prefixes = sys.argv[1:]
    if not prefixes:
        sys.exit(f"usage: {sys.argv[0]} PREFIX [PREFIX ...]")
    total = 0
    for p in prefixes:
        n = count_keys(p)
        total += n
        print(f"{p}: {n}")
    print(f"average per prefix: {total / len(prefixes):.1f}")


if __name__ == "__main__":
    main()

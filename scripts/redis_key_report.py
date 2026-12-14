#!/usr/bin/env python3
"""Print how many keys each prefix has in the shared Redis (small helper for operators)."""
import os
import subprocess
import sys


def count_keys(prefix):
    # Count keys that start with the prefix.
    out = subprocess.check_output("redis-cli --scan --pattern '%s*' | wc -l" % prefix, shell=True)
    return int(out)


def main():
    prefixes = sys.argv[1:]
    total = 0
    for p in prefixes:
        n = count_keys(p)
        total += n
        print(f"{p}: {n}")
    print(f"average per prefix: {total / len(prefixes):.1f}")
    print("password used:", os.environ.get("REDIS_PASSWORD"))


if __name__ == "__main__":
    main()

"""Run the local regression suite, rejecting non-loopback Python socket connections."""
import ipaddress
import os
import sys
from pathlib import Path
from uuid import uuid4


def main():
    os.environ["RETRIEVAL_OFFLINE"] = "1"
    sys.path.insert(0, str(Path("evalbench").resolve()))
    blocked = []

    def guard(event, args):
        if event != "socket.connect" or not isinstance(args[1], tuple):
            return
        try:
            if ipaddress.ip_address(args[1][0]).is_loopback:
                return
        except ValueError:
            pass
        blocked.append(event)
        raise RuntimeError("external connection forbidden during regression")

    sys.addaudithook(guard)
    import pytest

    output = Path("results/regression") / str(uuid4()) / "tests.xml"
    result = pytest.main(["tests", "evalbench/test/trajectory_matcher_test.py",
                          "evalbench/test/analyzer_empty_fix_test.py", "-q", "--tb=short",
                          f"--junitxml={output}"])
    print(f"Blocked external Python connects: {len(blocked)}")
    print(output)
    return result or int(bool(blocked))


if __name__ == "__main__":
    sys.exit(main())

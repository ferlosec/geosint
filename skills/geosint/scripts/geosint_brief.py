"""Run geosint on one photo and print the brief an agent reports from.

    python geosint_brief.py PHOTO [--claim PLACE [--date YYYY-MM-DDTHH:MM]] [--time [--when TIME]] [--file] [--investigate]

Prints JSON: the answer, the deciding evidence rows, and evidence_file and result_file, the two files to
cite. The same brief as the MCP server's tools. Needs geosint installed in the same Python.
"""

import argparse
import json
import sys


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("path", help="Image file or image URL")
    ap.add_argument("--claim", default="", help="Check this claimed place instead of searching")
    ap.add_argument("--date", default="", help="Claimed local date or time, with --claim")
    ap.add_argument("--time", action="store_true", help="When was it taken")
    ap.add_argument("--when", default="", help="A time to test when the file has none: YYYY-MM-DD HH:MM[+HH:MM]")
    ap.add_argument("--file", action="store_true", help="File checks only: no model, no network")
    ap.add_argument("--investigate", action="store_true", help="The model also reads each quarter of the image")
    a = ap.parse_args()
    try:
        from geosint import mcp
    except ImportError:
        print(json.dumps({"error": "geosint is not installed in this Python: pipx install git+https://github.com/ferlosec/geosint"}))
        return 1
    if a.file:
        tool, args = "file_checks", {"path": a.path}
    elif a.claim:
        tool, args = "check_claim", {"path": a.path, "place": a.claim, "date": a.date}
    elif a.time:
        tool, args = "capture_time", {"path": a.path, "when": a.when}
    else:
        tool, args = ("investigate" if a.investigate else "locate"), {"path": a.path, "when": a.when}
    rep = mcp.Server().handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}})
    res = rep["result"]
    print(res["content"][0]["text"] if res["isError"] else json.dumps(res["structuredContent"], indent=2))
    return 1 if res["isError"] else 0


if __name__ == "__main__":
    sys.exit(main())

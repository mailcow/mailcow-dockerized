#!/usr/bin/env python3
"""Compares Trivy JSON reports: fixable HIGH and CRITICAL vulnerabilities before and after a build."""

import argparse
import json
import re
import sys

SEVERITIES = {"HIGH", "CRITICAL"}
SAFE_RE = re.compile(r"[^A-Za-z0-9._:+@/-]")


def safe(value):
    return SAFE_RE.sub("?", str(value))[:100]


def severities(report):
    """Returns {"<id> <package>": severity} of the findings with a fixed version."""
    found = {}
    for result in report.get("Results") or []:
        for vuln in result.get("Vulnerabilities") or []:
            severity = vuln.get("Severity")
            if vuln.get("FixedVersion") and severity in SEVERITIES:
                key = f"{safe(vuln.get('VulnerabilityID'))} {safe(vuln.get('PkgName'))}"
                if found.get(key) != "CRITICAL":
                    found[key] = severity
    return found


def fixable(report):
    """Returns the set of "<id> <package>" with a fixed version."""
    return set(severities(report))


def compare(old, new):
    before = fixable(old) if old is not None else set()
    after = fixable(new)
    return {
        "fixed": sorted(before - after),
        "remaining": sorted(before & after),
        "added": sorted(after - before),
    }


def load(path):
    if not path:
        return None
    with open(path, encoding="utf-8") as f:
        report = json.load(f)
    if not isinstance(report, dict):
        raise ValueError(f"{path} is not a Trivy JSON report")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("compare", help="fixed, remaining and added vulnerabilities as JSON")
    p.add_argument("--old", help="report of the published image, missing for a new image")
    p.add_argument("--new", required=True)
    p = sub.add_parser("row", help="markdown table row: image | before | after | fixed | added")
    p.add_argument("--name", required=True)
    p.add_argument("--old")
    p.add_argument("--new", required=True)
    args = parser.parse_args(argv)
    try:
        old, new = load(args.old), load(args.new)
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    result = compare(old, new)
    if args.command == "compare":
        print(json.dumps(result))
    else:
        before = "-" if old is None else len(result["fixed"]) + len(result["remaining"])
        after = len(result["remaining"]) + len(result["added"])
        print(f"| {safe(args.name)} | {before} | {after} | {len(result['fixed'])} | {len(result['added'])} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())

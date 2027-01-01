import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "helper-scripts", "ci"))
import vulns  # noqa: E402


def vuln(vid, pkg, fixed="1.1", severity="HIGH"):
    return {"VulnerabilityID": vid, "PkgName": pkg, "InstalledVersion": "1.0", "FixedVersion": fixed, "Severity": severity}


OLD = {"Results": [
    {"Target": "alpine 3.24", "Class": "os-pkgs", "Vulnerabilities": [
        vuln("CVE-2026-1", "busybox"),
        vuln("CVE-2026-1", "busybox-binsh"),
        vuln("CVE-2026-2", "libcrypto3", severity="CRITICAL"),
        vuln("CVE-2026-3", "zlib", fixed=""),
        vuln("CVE-2026-4", "curl", severity="MEDIUM"),
    ]},
    {"Target": "Python", "Class": "lang-pkgs", "Vulnerabilities": [vuln("CVE-2025-47273", "setuptools")]},
    {"Target": "empty", "Class": "os-pkgs", "Vulnerabilities": None},
]}
NEW = {"Results": [
    {"Target": "alpine 3.24", "Class": "os-pkgs", "Vulnerabilities": [vuln("CVE-2026-9", "musl")]},
    {"Target": "Python", "Class": "lang-pkgs", "Vulnerabilities": [vuln("CVE-2025-47273", "setuptools")]},
]}


class VulnsTest(unittest.TestCase):
    def test_only_fixable_high_and_critical(self):
        self.assertEqual(vulns.fixable(OLD), {
            "CVE-2026-1 busybox", "CVE-2026-1 busybox-binsh", "CVE-2026-2 libcrypto3", "CVE-2025-47273 setuptools",
        })
        self.assertEqual(vulns.fixable({}), set())

    def test_compare(self):
        self.assertEqual(vulns.compare(OLD, NEW), {
            "fixed": ["CVE-2026-1 busybox", "CVE-2026-1 busybox-binsh", "CVE-2026-2 libcrypto3"],
            "remaining": ["CVE-2025-47273 setuptools"],
            "added": ["CVE-2026-9 musl"],
        })

    def test_new_image_without_old_report(self):
        self.assertEqual(vulns.compare(None, NEW)["added"], ["CVE-2025-47273 setuptools", "CVE-2026-9 musl"])

    def test_values_are_made_safe_for_markdown(self):
        report = {"Results": [{"Vulnerabilities": [vuln("CVE-1 | <b>", "pkg`x`\n")]}]}
        self.assertEqual(vulns.fixable(report), {"CVE-1????b? pkg?x??"})

    def run_main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = vulns.main(list(args))
        return code, out.getvalue()

    def test_row_and_compare_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            old, new = os.path.join(tmp, "old.json"), os.path.join(tmp, "new.json")
            with open(old, "w") as f:
                json.dump(OLD, f)
            with open(new, "w") as f:
                json.dump(NEW, f)
            self.assertEqual(self.run_main("row", "--name", "nginx", "--old", old, "--new", new),
                             (0, "| nginx | 4 | 2 | 3 | 1 |\n"))
            self.assertEqual(self.run_main("row", "--name", "olefy", "--new", new), (0, "| olefy | - | 2 | 0 | 2 |\n"))
            code, out = self.run_main("compare", "--old", old, "--new", new)
            self.assertEqual((code, json.loads(out)["remaining"]), (0, ["CVE-2025-47273 setuptools"]))
            with open(new, "w") as f:
                f.write("[]")
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(self.run_main("compare", "--new", new)[0], 1)


if __name__ == "__main__":
    unittest.main()

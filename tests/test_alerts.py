"""The alert list: each line comes from a check, says what to do, and leaves when its cause does."""

from __future__ import annotations

import unittest

from hub.checks.alerts import alert_list


def state(**parts) -> dict:
    quiet = {"services": [], "hygiene": {"rows": []}, "contested_ports": {"rows": []}, "drift": {"rows": []},
             "package_drift": {"rows": []}, "test_results": {"suites": []}, "issues": {"repos_list": []},
             "work_error": None}
    return {**quiet, **parts}


def repository(*findings: tuple[str, str], name: str = "shop") -> dict:
    return {"rows": [{"id": name, "name": name, "findings": [{"kind": kind, "detail": detail, "why": ""}
                                                            for kind, detail in findings]}]}


class AlertList(unittest.TestCase):
    def test_nothing_wrong_is_an_empty_list(self):
        services = [{"project": "shop", "name": "web", "state": "running"}, {"project": "shop", "name": "api", "state": "stopped"}]
        suite = {"project": "shop", "suite": "unit", "failed": 0, "error": None, "tests": 3}
        issues = {"repos_list": [{"slug": "o/shop", "error": None}]}
        self.assertEqual(alert_list(state(services=services, test_results={"suites": [suite]}, issues=issues)), [])

    def test_every_check_puts_its_findings_on_the_list_with_what_to_do(self):
        lines = alert_list(state(
            services=[{"project": "shop", "name": "web", "state": "crashed"},
                      {"project": "shop", "name": "api", "state": "occupied", "port": 8100}],
            test_results={"suites": [{"project": "shop", "suite": "unit", "failed": 2, "tests": 9, "error": None}]},
            hygiene=repository(("uncommitted", "3 files are not committed")),
            contested_ports={"rows": [{"port": 8100, "claims": [{"project": "shop", "service": "web"},
                                                                {"project": "blog", "service": "web"}]}]},
            drift={"rows": [{"name": "shop", "findings": [{"kind": "broken-link", "doc": "README.md", "detail": "gone.md"}]}]},
            package_drift={"rows": [{"ecosystem": "npm", "name": "astro", "severity": "failure",
                                     "pins": [{"spec": "4.0.0"}, {"spec": "5.0.0"}]}]},
            issues={"repos_list": [{"slug": "o/shop", "error": "gh unavailable"}]},
            work_error="tasks could not be read"))
        self.assertEqual(len(lines), 9)
        self.assertIn("links to gone.md, which is not there", [line["what"] for line in lines])
        self.assertEqual({line["tab"] for line in lines}, {"tasks", "services", "checks", "repositories"})
        for line in lines:
            self.assertTrue(line["about"] and line["what"] and line["action"], line)

    def test_what_is_broken_comes_before_what_is_only_untidy(self):
        lines = alert_list(state(
            services=[{"project": "zoo", "name": "web", "state": "crashed"}],
            test_results={"suites": [{"project": "ant", "suite": "unit", "failed": 1, "tests": 1, "error": None}]},
            hygiene=repository(("merged-branch", "1 merged branch"), ("unpushed", "2 commits not pushed"), name="bee")))
        self.assertEqual([(line["about"], line["tone"]) for line in lines],
                         [("zoo: web", "failure"), ("ant: unit", "failure"), ("bee", "notice"), ("bee", "notice")])
        self.assertEqual([line["what"] for line in lines][2:], ["2 commits not pushed", "1 merged branch"])

    def test_a_line_leaves_when_its_cause_does(self):
        before = state(hygiene=repository(("uncommitted", "3 files"), ("unpushed", "1 commit")))
        self.assertEqual(len(alert_list(before)), 2)
        # When the work is committed, the next state has one finding and the list one line
        after = state(hygiene=repository(("unpushed", "2 commits")))
        self.assertEqual([line["what"] for line in alert_list(after)], ["2 commits"])

    def test_a_finding_of_a_kind_with_no_written_advice_still_says_where_to_look(self):
        [line] = alert_list(state(hygiene=repository(("something-new", "a new thing"))))
        self.assertIn("Open Checks", line["action"])


if __name__ == "__main__":
    unittest.main()

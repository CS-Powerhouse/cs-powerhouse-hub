"""Tests for npmrange.py -- whether npm specs can agree on one version."""

from __future__ import annotations

import unittest

from hub.data.npmrange import NpmRange


class AgreeTests(unittest.TestCase):
    def test_an_exact_pin_inside_the_range_agrees(self) -> None:
        for specs in (["0.8.4", "^0.8.4"], ["0.1.8", "~0.1.8"], ["0.0.12", "~0.0.1"],
                      ["v1.2.3", "^1.0.0"], ["~0.1.116", "~0.1.117"], ["0.2.0", ">=0.1.25"]):
            with self.subTest(specs=specs):
                self.assertTrue(NpmRange.agree(specs))

    def test_versions_no_one_install_satisfies_disagree(self) -> None:
        for specs in (["0.1.120", "0.1.127"], ["0.0.3", "~0.0.4"], ["0.7.0", "^0.8.0"],
                      ["0.9.0", "~0.8.0"], ["^0.0.3", "0.0.4"], ["0.1.0", "<0.1.0"]):
            with self.subTest(specs=specs):
                self.assertFalse(NpmRange.agree(specs))

    def test_a_spec_it_cannot_read_never_agrees(self) -> None:
        for specs in (["0.8.4", "github:owner/x#v0.8.4"], ["1.x", "1.0.0"], ["^1 || ^2", "1.0.0"]):
            with self.subTest(specs=specs):
                self.assertFalse(NpmRange.agree(specs))


if __name__ == "__main__":
    unittest.main()

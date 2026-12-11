"""What the request guard lets through: the launch token, this machine's address, this page's origin."""

from __future__ import annotations

import unittest

from hub.http.token import LaunchToken, RequestGuard

PORT = 8765
HOST = {"Host": f"127.0.0.1:{PORT}"}


class LaunchTokenTests(unittest.TestCase):
    def test_each_launch_makes_a_different_token(self) -> None:
        self.assertNotEqual(LaunchToken.generate().launch_url("x"), LaunchToken.generate().launch_url("x"))

    def test_the_launch_link_carries_the_token_in_the_fragment_only(self) -> None:
        # Given a token, when the link is made, then the token is after '#', which a browser never sends
        url = LaunchToken("abc").launch_url("http://127.0.0.1:8765")
        self.assertEqual(url, "http://127.0.0.1:8765/#token=abc")

    def test_a_turned_off_token_admits_anyone_and_links_without_a_fragment(self) -> None:
        token = LaunchToken.disabled()
        self.assertFalse(token.required)
        self.assertTrue(token.admits(None))
        self.assertEqual(token.launch_url("http://127.0.0.1:1"), "http://127.0.0.1:1/")


class RequestGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.guard = RequestGuard(LaunchToken("secret"), PORT)

    def status(self, path: str, **headers: str) -> int | None:
        refusal = self.guard.refusal(path, {**HOST, **{key.replace("_", "-"): v for key, v in headers.items()}})
        return refusal.status if refusal else None

    def test_an_api_call_with_no_token_is_refused(self) -> None:
        self.assertEqual(self.status("/api/state"), 401)

    def test_an_api_call_with_the_wrong_token_is_refused(self) -> None:
        self.assertEqual(self.status("/api/state", X_Hub_Token="guess"), 401)

    def test_an_api_call_with_the_launch_token_is_served(self) -> None:
        self.assertIsNone(self.status("/api/state", X_Hub_Token="secret"))

    def test_health_and_the_page_itself_need_no_token(self) -> None:
        self.assertIsNone(self.status("/api/health"))
        self.assertIsNone(self.status("/"))

    def test_a_host_that_is_not_this_machine_is_refused_even_with_the_token(self) -> None:
        # Given a DNS-rebinding page, whose requests name its own host
        refusal = self.guard.refusal("/api/state", {"Host": "attacker.example:8765", "X-Hub-Token": "secret"})
        self.assertEqual(refusal.status if refusal else None, 421)

    def test_every_spelling_of_this_machine_is_accepted(self) -> None:
        for host in (f"localhost:{PORT}", f"[::1]:{PORT}", "127.0.0.1"):
            with self.subTest(host=host):
                self.assertIsNone(self.guard.refusal("/api/health", {"Host": host}))

    def test_a_request_from_another_sites_page_is_refused(self) -> None:
        self.assertEqual(self.status("/api/health", Origin="https://attacker.example"), 403)
        self.assertEqual(self.status("/api/health", Sec_Fetch_Site="cross-site"), 403)

    def test_this_pages_own_origin_is_accepted(self) -> None:
        self.assertIsNone(self.status("/api/state", Origin=f"http://localhost:{PORT}", X_Hub_Token="secret"))

    def test_the_same_page_on_another_port_is_another_origin(self) -> None:
        self.assertEqual(self.status("/api/state", Origin="http://127.0.0.1:9999", X_Hub_Token="secret"), 403)


if __name__ == "__main__":
    unittest.main()

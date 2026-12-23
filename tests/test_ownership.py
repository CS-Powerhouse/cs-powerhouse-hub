"""A framework started with `-m` says what is running, never whose app it is.

Stop ends every process this calls the service's own, so a claim made on the framework
alone ended another project's server that had taken the port.
"""

import unittest

from hub.process.ownership import OwnershipResolver


def claims(args: list[str], cmdline: str) -> bool:
    return OwnershipResolver.matches_command({"cmdline": cmdline}, {"args": args})


class SharedModules(unittest.TestCase):
    def test_another_projects_server_on_the_same_framework_is_not_claimed(self):
        for module in ("flask", "http.server", "streamlit", "uvicorn"):
            with self.subTest(module=module):
                self.assertFalse(claims(["-m", module, "run", "--port", "5000"], f"python -m {module} run --port 5000"))

    def test_what_the_framework_was_told_to_serve_still_identifies_it(self):
        self.assertTrue(claims(["-m", "uvicorn", "app.main:app"], "python -m uvicorn app.main:app --port 5000"))
        self.assertTrue(claims(["-m", "http.server", "--directory", "build/web"],
                               r"python -m http.server --directory build\web"))
        self.assertFalse(claims(["-m", "http.server", "--directory", "build/web"],
                                "python -m http.server --directory dist/other"))

    def test_a_framework_declared_as_the_program_does_not_claim_another_projects_server(self):
        for program in ("uvicorn", "flask", "streamlit"):
            with self.subTest(program=program):
                self.assertFalse(OwnershipResolver.matches_executable(
                    {"cmdline": rf"C:\other\.venv\Scripts\{program}.exe other.main:app --port 5000"},
                    {"executable": program}))

    def test_a_projects_own_module_still_identifies_it(self):
        self.assertTrue(claims(["-m", "stream_hub"], "python.exe -m stream_hub"))
        self.assertTrue(claims(["-m", "shop.server"], "python.exe -m shop.server"))


if __name__ == "__main__":
    unittest.main()

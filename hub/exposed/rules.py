"""What counts as a secret in one file's text.

Judged by key shapes their issuers publish, by private key blocks, and by secret-named
lines in env files. Few false alarms matter more than catching everything. A `Match`
carries no part of the value: that is the one rule the rest of the app relies on.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath

#: On the finding's line or the line above it, this says "not a secret". Nothing is stored elsewhere.
MARKER = "hub:not-a-secret"

PRIVATE_KEY = "private key"
ENV_PASSWORD = "password in an env file"  # noqa: S105 - the name of a kind, not a value
ENV_SECRET = "secret in an env file"  # noqa: S105 - the name of a kind, not a value
URL_PASSWORD = "password in a connection address"  # noqa: S105 - the name of a kind, not a value
KEY_STORE = "private key store file"

#: How far into a line a variable name is looked for, so a minified file costs nothing.
_NAME_REACH = 200

_EXAMPLE_PARTS = frozenset({"example", "examples", "sample", "samples", "template", "tmpl", "dist"})
_KEY_STORE_SUFFIXES = frozenset({".pfx", ".p12", ".jks", ".keystore"})
#: Android's throwaway signing key, whose password everyone knows.
_PUBLIC_KEY_STORES = frozenset({"debug.keystore"})


@dataclass(frozen=True)
class Match:
    """One secret found, by name: `line` is 0 when the whole file is the finding."""

    kind: str
    line: int
    variable: str = ""


@dataclass(frozen=True)
class _Shape:
    kind: str
    #: Text a match must contain, so most files are never searched at all.
    hints: tuple[str, ...]
    pattern: re.Pattern[str]


def _shape(kind: str, hints: tuple[str, ...], pattern: str) -> _Shape:
    return _Shape(kind, hints, re.compile(r"(?<![A-Za-z0-9_-])(?:" + pattern + r")(?![A-Za-z0-9_-])"))


_GOOGLE = "Google API key"

_SHAPES = (
    _shape("Stripe live key", ("_live_",), r"(?:sk|rk)_live_[A-Za-z0-9]{20,}"),
    _shape("AWS access key ID", ("AKIA",), r"AKIA[0-9A-Z]{16}"),
    _shape("GitHub token", ("ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_"),
           r"gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,}"),
    _shape("GitLab token", ("glpat-",), r"glpat-[A-Za-z0-9_-]{20,}"),
    _shape("Slack token", ("xox",), r"xox[abprs]-[0-9]{8,}-[A-Za-z0-9-]{10,}"),
    _shape("Slack webhook address", ("hooks.slack.com",),
           r"https://hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/[A-Za-z0-9]{20,}"),
    _shape("Anthropic API key", ("sk-ant-",), r"sk-ant-[A-Za-z0-9_-]{40,}"),
    _shape("OpenAI API key", ("sk-",), r"sk-(?:proj|svcacct)-[A-Za-z0-9_-]{40,}|sk-[A-Za-z0-9]{48}"),
    _shape(_GOOGLE, ("AIza",), r"AIza[0-9A-Za-z_-]{35}"),
    _shape("SendGrid API key", ("SG.",), r"SG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}"),
    _shape("npm token", ("npm_",), r"npm_[A-Za-z0-9]{36}"),
    _shape("PyPI token", ("pypi-",), r"pypi-AgEIcHlwaS5vcmc[A-Za-z0-9_-]{50,}"),
)

#: A Firebase web or app config publishes its Google key on purpose.
_FIREBASE_FILES = frozenset({"google-services.json", "googleservice-info.plist"})
_FIREBASE_WORDS = ("firebaseapp.com", "messagingSenderId", "mobilesdk_app_id")

_KEY_HEADER = re.compile(r"-----BEGIN [A-Z0-9 ]{0,30}PRIVATE KEY(?: BLOCK)?-----")
#: How much after a header is read for the key material that tells a key from a mention of one.
_KEY_BODY_REACH = 600
_KEY_MATERIAL = re.compile(r"[A-Za-z0-9+/=]{40,}")
_ARMOR_HEADER = re.compile(r"[A-Za-z][A-Za-z-]*: .*")

#: Words in a made-up value.
_FILLER = ("example", "xxxx", "changeme", "change-me", "change_me", "your", "dummy", "placeholder", "fake",
           "sample", "redacted", "replace", "insert")
_RUN = re.compile(r"(.)\1{5}")
_SEQUENCES = ("1234567890", "0123456789", "abcdefgh")
_EMPTY_WORDS = frozenset({"password", "passwd", "secret", "token", "test", "testing", "none", "null", "undefined",
                          "true", "false", "changeit", "admin", "root", "postgres", "mysql", "default", "pass",
                          "todo", "guest", "user", "value", "key"})
#: A value that only points somewhere else: another variable, a vault, an encrypted form.
_REFERENCE = re.compile(r"\$\{?\w+\}?|%\w+%|\$\(.*\)|\{\{.*\}\}|<.*>|(?:op|vault|ref\+|encrypted|enc):.*|\.{1,2}/.*")
_SHORTEST_VALUE = 4
#: Where a key is kept, not the key: an absolute path of two names or more.
_ABSOLUTE_PATH = re.compile(r"(?:~|[A-Za-z]:)?(?:[\\/]+[\w.-]+){2,}[\\/]?")
#: A shell's "this variable, or else that": `${NAME:-default}`.
_DEFAULTED = re.compile(r"\$\{\w+:?[-=]([^{}]*)\}")
#: Shorter than this, or without both letters and digits, a default is a stand-in for local use.
_REAL_DEFAULT_LENGTH = 8

_ASSIGNMENT = re.compile(r"^[ \t]*(?:export[ \t]+|set[ \t]+|\$env:)?([A-Za-z_][A-Za-z0-9_.-]{0,63})[ \t]*=(.*)$",
                         re.MULTILINE)
_SECRET_NAME = re.compile(
    r"(?:PASSWORD|PASSWD|PASSPHRASE|_PASS|_PWD|SECRET|TOKEN|SECRET_KEY_BASE|"
    r"(?:API|PRIVATE|SECRET|ACCESS|SIGNING|ENCRYPTION|APP|AUTH)_?KEY)(?:_\d+)?$")
_PASSWORD_NAME = re.compile(r"PASS|PWD")
#: Variables a build puts into the pages it serves: public by design.
_PUBLIC_PREFIXES = ("VITE_", "NEXT_PUBLIC_", "NUXT_PUBLIC_", "PUBLIC_", "REACT_APP_", "EXPO_PUBLIC_", "GATSBY_")
_URL_WITH_PASSWORD = re.compile(r"[a-z][a-z0-9+.-]{1,20}://[^\s:/@'\"]{0,100}:([^\s@/'\"]{1,200})@")

#: An address's scheme and whoever signs in with it; the quantifiers are bounded so a long line stays quick.
_URL_CREDENTIALS = re.compile(r"(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]{1,20}://)([^\s/'\"<>]{1,300})@")

_NAMED_BEFORE = re.compile(
    r"\s*(?:(?:export|set|const|let|var)\s+|\$env:|-\s+)?[\"']?([A-Za-z_][\w.-]{0,63})[\"']?"
    r"\s*(?::=|[:=])\s*(?:[\"'`]?Bearer\s+)?[\"'`]?")


def is_example(path: str) -> bool:
    """Whether the file says by its name that it holds placeholders."""
    return any(part in _EXAMPLE_PARTS for part in re.split(r"[._-]", PurePosixPath(path).name.lower()))


def is_env_file(path: str) -> bool:
    name = PurePosixPath(path).name.lower()
    return name == ".env" or name.startswith(".env.") or name.endswith(".env")


def is_key_store(path: str) -> bool:
    """A binary store of private keys, judged by name since it cannot be read as text."""
    name = PurePosixPath(path).name.lower()
    return PurePosixPath(name).suffix in _KEY_STORE_SUFFIXES and name not in _PUBLIC_KEY_STORES


#: What stands in for a removed value: a key known by its shape, or a secret known by where it sits.
HIDDEN = ("[key]", "[hidden]")


def redacted(text: str) -> str:
    """The text with every key shape, private key block and address credential left out."""
    if "PRIVATE KEY" in text:
        text = _without_key_blocks(text)
    for shape in _SHAPES:
        if any(hint in text for hint in shape.hints):
            text = shape.pattern.sub(HIDDEN[0], text)
    return _URL_CREDENTIALS.sub(_without_credentials, text) if "://" in text else text


def _without_key_blocks(text: str) -> str:
    """Each private key header and what follows it, up to its end line or the next header."""
    headers = list(_KEY_HEADER.finditer(text))
    if not headers:
        return text
    kept, position = [], 0
    for header, after in zip(headers, [*headers[1:], None], strict=True):
        if header.start() < position:
            continue
        limit = after.start() if after else len(text)
        end = text.find("-----END", header.end(), limit)
        kept.append(text[position:header.end()] + " " + HIDDEN[0] + " ")
        position = limit if end < 0 else end
    return "".join(kept) + text[position:]


def _without_credentials(address: re.Match[str]) -> str:
    """A web address loses all of who signs in, since a token is often given as the name; others keep the name."""
    scheme, who = address.group(1), address.group(2)
    name, colon, password = who.partition(":")
    if colon and password:
        return f"{scheme}{'' if scheme.lower().startswith('http') else name + ':'}{HIDDEN[1]}@"
    return f"{scheme}{HIDDEN[1]}@" if scheme.lower().startswith("http") else address.group()


def is_secret_name(name: str) -> bool:
    """Whether a setting's name says its value is a secret."""
    upper = re.sub(r"[.-]", "_", name.upper())
    return bool(_SECRET_NAME.search(upper)) and not upper.startswith(_PUBLIC_PREFIXES)


def _is_filler(token: str) -> bool:
    lower = token.lower()
    return bool(_RUN.search(lower)) or any(word in lower for word in (*_FILLER, *_SEQUENCES))


def is_placeholder(value: str) -> bool:
    return (len(value) < _SHORTEST_VALUE or value.lower() in _EMPTY_WORDS or "***" in value or "..." in value
            or len(set(value)) == 1 or bool(_REFERENCE.fullmatch(value)) or _is_filler(value))


def _looks_random(text: str) -> bool:
    return len(text) >= 20 and all(re.search(kind, text) for kind in ("[a-z]", "[A-Z]", "[0-9]"))


def _is_path(value: str) -> bool:
    # A long mixed-case segment is more likely a key that happens to hold slashes.
    return bool(_ABSOLUTE_PATH.fullmatch(value)) and not any(map(_looks_random, re.split(r"[\\/]", value)))


def is_harmless(name: str, value: str) -> bool:
    """Whether a secret-named setting's value is plainly not the secret itself."""
    defaulted = _DEFAULTED.fullmatch(value)
    if defaulted:
        value = defaulted.group(1)
        real = (len(value) >= _REAL_DEFAULT_LENGTH and re.search("[0-9]", value)
                and re.search("[A-Za-z]", value))
        return not real or is_placeholder(value)
    if value.isdigit() and not _PASSWORD_NAME.search(name.upper()):
        return True  # a limit or a lifetime, such as MAX_TOKEN=4096
    return is_placeholder(value) or _is_path(value)


def _value_of(rest: str) -> str:
    """An env line's value without its quotes or trailing comment."""
    rest = rest.strip()
    if rest[:1] in ("'", '"'):
        return rest[1:].split(rest[0], 1)[0]
    # One space, not a run of them: `\s+#` tries every start within a run, which a long one makes slow.
    return re.split(r"\s#", rest, maxsplit=1)[0].rstrip()


class _Lines:
    """Turns a position in a text into its line, and knows which lines the person has cleared."""

    def __init__(self, text: str) -> None:
        self._text = text
        self._starts = [0, *(match.end() for match in re.finditer("\n", text))]
        # Worked out once: asking each finding's line again would cost the line's length every time.
        self._marked = {self.number(found.start()) for found in re.finditer(re.escape(MARKER), text, re.IGNORECASE)}

    def number(self, position: int) -> int:
        return bisect_right(self._starts, position)

    def before(self, position: int) -> str:
        """What the line holds ahead of `position`; nothing when that is too long to begin with a variable."""
        start = self._starts[self.number(position) - 1]
        return self._text[start:position] if position - start <= _NAME_REACH else ""

    def cleared(self, line: int) -> bool:
        return line in self._marked or line - 1 in self._marked


class SecretRules:
    """Reads one file's text and names what in it is a secret."""

    def matches(self, path: str, text: str) -> list[Match]:
        lines = _Lines(text)
        found = [*self._shapes(path, text, lines), *self._private_keys(text, lines)]
        if is_env_file(path):
            # A line already named by its key's shape is not named a second time for its variable.
            named = {match.line for match in found}
            found.extend(match for match in self._env(text, lines) if match.line not in named)
        return [match for match in found if not lines.cleared(match.line)]

    def _shapes(self, path: str, text: str, lines: _Lines) -> Iterator[Match]:
        for shape in _SHAPES:
            if not any(hint in text for hint in shape.hints):
                continue
            if shape.kind == _GOOGLE and self._is_firebase(path, text):
                continue
            for match in shape.pattern.finditer(text):
                if not _is_filler(match.group()):
                    yield Match(shape.kind, lines.number(match.start()), self._name_before(lines.before(match.start())))

    @staticmethod
    def _is_firebase(path: str, text: str) -> bool:
        return PurePosixPath(path).name.lower() in _FIREBASE_FILES or any(word in text for word in _FIREBASE_WORDS)

    @staticmethod
    def _name_before(prefix: str) -> str:
        """The variable a value is assigned to, only when the line begins with it."""
        named = _NAMED_BEFORE.fullmatch(prefix)
        if not named:
            return ""
        name = named.group(1)
        # A "name" that looks random may itself be part of a secret.
        return "" if _looks_random(name) or redacted(name) != name else name

    def _private_keys(self, text: str, lines: _Lines) -> Iterator[Match]:
        if "PRIVATE KEY" in text:
            for header in _KEY_HEADER.finditer(text):
                if self._has_key_material(text[header.end():header.end() + _KEY_BODY_REACH]):
                    yield Match(PRIVATE_KEY, lines.number(header.start()), self._name_before(lines.before(header.start())))
        if text.startswith("PuTTY-User-Key-File-") and "Private-Lines:" in text:
            yield Match(PRIVATE_KEY, 1)

    @staticmethod
    def _has_key_material(body: str) -> bool:
        """Whether a header is followed by a key, rather than by prose or code that mentions one."""
        for line in body.replace("\\r", "").replace("\\n", "\n").split("\n"):
            line = line.strip()
            if line and not _ARMOR_HEADER.fullmatch(line):
                return bool(_KEY_MATERIAL.match(line))
        return False

    def _env(self, text: str, lines: _Lines) -> Iterator[Match]:
        for assignment in _ASSIGNMENT.finditer(text):
            name, value = assignment.group(1), _value_of(assignment.group(2))
            upper = re.sub(r"[.-]", "_", name.upper())
            line = lines.number(assignment.start(1))
            address = _URL_WITH_PASSWORD.search(value)
            if address:
                if not is_placeholder(address.group(1)):
                    yield Match(URL_PASSWORD, line, name)
            elif is_secret_name(name) and not is_harmless(name, value):
                yield Match(ENV_PASSWORD if _PASSWORD_NAME.search(upper) else ENV_SECRET, line, name)

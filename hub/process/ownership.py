"""Determine whether a running process belongs to a declared service.

Ownership has several signals, tried strongest first, because no single one
answers for every real service: the hub's own launch record (see
``matches_record``), the project path appearing in the process itself
(``owns``), the shape of the command line (``matches_command``), and the name
of the program (``matches_executable``). A service started from a shell that
resolved a bare ``python`` on PATH carries no trace of its project in either
its executable or its arguments — only in *which* arguments they are, which
is what the command-line signal reads.

A container-backed service has none of those, because on Windows it has no
process of its own: the engine runs it inside a VM and publishes its port
through a relay that names nothing. ``matches_container`` asks the engine
instead. It is deliberately not folded into ``matches_service``, which also
picks the PIDs that Stop kills — see its docstring.

Ownership is reported as owned/unknown rather than owned/foreign on purpose.
A process whose command line does not mention the project path might still be
that project (a shell launched from its directory carries no such evidence),
so the honest answer is "something else is here, and here is its name and
PID" — the human decides. Claiming "foreign" on that evidence would cry wolf.
"""

from __future__ import annotations

import itertools
import os
import re
import time
from collections.abc import Iterable

from hub.process.sockets import SocketProbe

# A process that already existed before the hub launched anything cannot be
# the process the hub launched, however well its PID matches -- Windows
# reuses PIDs. The slack absorbs clock granularity, not real elapsed time.
CLOCK_SLACK_SECONDS: int = 10

# Ports, IPs and version numbers -- carry no identity, and differ routinely
# between what a manifest declares and how a process was actually started.
# Bare addresses, and the host:port form PHP's -S takes as a single word.
ADDRESS_LIKE = re.compile(r"^(?:localhost|[\d.]+)(?::\d+)?$")

# Flags a manifest uses to name the interface a service binds. `-h` is
# deliberately absent: on most CLIs it is help, not host, and reading a help
# flag as a bind address would invent a claim the manifest never made.
HOST_FLAGS: set[str] = {"--host", "--hostname", "--bind", "--address", "--addr", "--listen", "-b"}

# Executables that name a runtime rather than a program. Seeing one in a
# command line says nothing about which service it is, because half the
# machine is running them. A manifest declaring one is recognised by its
# arguments instead -- see matches_command.
GENERIC_EXECUTABLES: set[str] = {
    "python", "pythonw", "python3", "py", "node", "npm", "npx", "deno", "bun",
    "cmd", "powershell", "pwsh", "sh", "bash", "java", "ruby", "php", "dotnet",
    "uv", "uvx", "perl", "go",
}

# Modules many projects start the same way. `python -m flask run` says which
# framework is running, never whose app it is, so the module alone must not
# identify a service: Stop ends whatever this file calls the service's own.
GENERIC_MODULES: set[str] = {
    "flask", "django", "uvicorn", "gunicorn", "hypercorn", "daphne", "granian", "waitress",
    "fastapi", "quart", "sanic", "aiohttp.web", "streamlit", "gradio", "panel", "bokeh",
    "jupyter", "jupyterlab", "notebook", "mkdocs", "sphinx_autobuild", "tensorboard.main",
    "http.server", "celery", "pytest", "unittest", "pip", "uv", "poetry", "pipenv", "venv",
}

# Container engines whose `ps` can be asked which container publishes a host
# port. A manifest declaring one of these does not start a long-lived process
# of its own -- see matches_container for why that breaks every other signal.
CONTAINER_RUNTIMES: set[str] = {"podman", "docker", "nerdctl"}
CONTAINER_TIMEOUT: int = 15
# Long enough that one scan sweep asks the engine once rather than once per
# container service, short enough that a container started by hand shows up
# on the next refresh rather than on the one after.
CONTAINER_CACHE_SECONDS: float = 5.0
CONTAINER_HOST_PORT = re.compile(r":(\d+)->")

#: A container is asked to stop, not killed, so it needs longer than a
#: process query: podman sends SIGTERM and waits for the workload to finish.
CONTAINER_STOP_TIMEOUT: int = 60


class OwnershipResolver:
    """Determines whether a running process belongs to a declared service.

    Encapsulates the five ownership signals and the container lifecycle
    operations. Stateless except for the container port cache, which is
    time-bounded and self-clearing.
    """

    _container_ports: dict = {}

    @staticmethod
    def owns(process: dict | None, project_path: str | None) -> bool:
        """Does this process look like it belongs to ``project_path``?"""
        if not process or not project_path:
            return False
        # Slashes normalized, as the sibling checks below do, and the path must
        # end at a separator, quote, space or the end: a bare substring let
        # `...\site` claim every process of `...\site-editor`.
        needle = str(project_path).lower().replace("\\", "/").rstrip("/")
        haystack = f"{process.get('exe', '')} {process.get('cmdline', '')}".lower().replace("\\", "/")
        return re.search(re.escape(needle) + r"(?=[/\s\"']|$)", haystack) is not None

    @staticmethod
    def matches_record(process: dict | None, record: dict | None) -> bool:
        """Is this PID still the process the hub recorded launching?

        This is the primary ownership signal for anything the hub started, and
        it exists because ``owns`` cannot answer for a large class of real
        services: an executable resolved from PATH with relative arguments --
        ``python -m http.server --directory build/web`` -- leaves the project
        path nowhere in its command line, and Windows does not expose a
        process's working directory to another process.
        """
        if not process or not record:
            return False
        created = process.get("created")
        started = record.get("started_at")
        return not (created and started and created + CLOCK_SLACK_SECONDS < started)

    @staticmethod
    def matches_command(process: dict | None, service: dict | None) -> bool:
        """Does the running command line look like this service's declared one?

        The third ownership signal, and the one that answers for a process
        started outside the hub from a shell that resolved a bare ``python``
        on PATH: neither the executable nor the command line then mentions the
        project, yet the arguments are still exactly the ones the manifest
        declares.

        Only ever compared against the process bound to the port this service
        declares, so the port has already narrowed the field to one candidate.
        That is what makes a distinctive argument like ``app.main:app`` evidence
        rather than a coincidence.

        Numeric and address-shaped arguments are ignored: a manifest saying
        ``--host 0.0.0.0`` and a process launched with ``--host 127.0.0.1``
        are the same service, and treating that as a mismatch would defeat the
        check on exactly the cases it exists for.
        """
        if not process or not service:
            return False
        cmdline = (process.get("cmdline") or "").lower().replace("\\", "/")
        if not cmdline:
            return False
        args = [str(item).lower() for item in (service.get("args") or [])]
        distinctive = [
            token for token in args
            if not token.startswith("-")
            and any(mark in token for mark in ".:/\\")
            and not ADDRESS_LIKE.match(token)
        ]
        module = OwnershipResolver.declared_module(args)
        if module in GENERIC_MODULES:
            distinctive = [token for token in distinctive if token != module]
            module = None
        if module and module not in distinctive:
            # `python -m shop_server` has no path-like argument, yet the module is
            # what names the program; it must follow `-m` on the running command line.
            if not re.search(rf"(^|\s)-m\s+{re.escape(module)}(\s|$)", cmdline.replace('"', "")):
                return False
        elif not distinctive:
            return False
        # Compare with separators normalised. A manifest is written with
        # forward slashes and Windows reports the same path back with
        # backslashes, so a literal substring test says "different service"
        # about one process.
        return all(OwnershipResolver._names(cmdline, token.replace("\\", "/")) for token in distinctive)

    @staticmethod
    def _names(cmdline: str, token: str) -> bool:
        """Is `token` a whole argument, or the end of one's path, on this command line?

        A bare substring let a manifest's `server.py` claim `test-server.py` and `app.py`
        claim `myapp.py`, and Stop ends whatever is claimed.
        """
        wanted = re.escape(token.rstrip("/") or token)
        return re.search(rf"""(?:^|[\s"'=/]){wanted}/?(?=$|[\s"'])""", cmdline) is not None

    @staticmethod
    def declared_module(args: list[str]) -> str | None:
        """The module a `-m <module>` manifest starts, or None."""
        for flag, value in itertools.pairwise(args):
            if flag == "-m" and value and not value.startswith("-"):
                return value
        return None

    @staticmethod
    def executable_stem(executable: str | None) -> str:
        """The bare program name a manifest or a process names, without path
        or extension. Shared because three checks compare against it -- the
        executable signal, the container signal, and whether a manifest's port
        is worth guessing an HTTP url for -- and a fourth copy is how they
        drift."""
        name = os.path.basename(str(executable or "").replace("\\", "/"))
        return os.path.splitext(name)[0].lower()

    @staticmethod
    def declared_bind(service: dict | None) -> str | None:
        """The address a service's manifest asks it to bind, or None.

        Only the explicit ``--host 0.0.0.0`` form is read. A manifest that
        says nothing gets None rather than a default, because silence is not a
        claim about the interface and guessing one is how a loopback service
        ends up described as reachable from the network.
        """
        args = (service or {}).get("args") or []
        for flag, value in itertools.pairwise(args):
            text = str(value)
            if str(flag).lower() in HOST_FLAGS and not text.startswith("-"):
                return text
        return None

    @staticmethod
    def binds_off_machine(service: dict | None) -> bool | None:
        """True/False as the manifest declares, or None where it does not
        say."""
        address = OwnershipResolver.declared_bind(service)
        return None if address is None else SocketProbe.reachable_off_machine(address)

    @staticmethod
    def matches_executable(process: dict | None, service: dict | None) -> bool:
        """Does the command line name the program this service declares?

        The fourth ownership signal, and the one that answers for a program
        installed on PATH and launched with nothing but flags. ``headroom proxy
        --port 8787`` and ``kanban --port 8028`` carry no path-like argument
        at all, so ``matches_command`` finds nothing distinctive and both
        machine-wide services reported ``occupied`` forever -- which in turn
        suppressed the health probe that would have confirmed them.

        Windows resolves the program to a full path in the command line, so a
        manifest saying ``headroom`` is met by
        ``...\\Scripts\\headroom.exe proxy --port 8787``, and one saying
        ``kanban`` by ``node ...\\node_modules\\kanban\\dist\\cli.js --port 8028``.

        Like ``matches_command``, this is only ever asked about the process
        bound to the port this service declares, so the port has already
        narrowed the field to one candidate -- which is what makes a name
        enough evidence. It is not enough for a runtime: a manifest declaring
        ``node`` would claim any node process on its port, and one declaring
        ``uvicorn`` any project's uvicorn, so those are refused here and left to ``matches_command``, which reads the arguments that do
        distinguish them.
        """
        if not process or not service:
            return False
        stem = OwnershipResolver.executable_stem(service.get("executable"))
        if not stem or stem in GENERIC_EXECUTABLES | GENERIC_MODULES:
            return False
        text = f"{process.get('exe', '')} {process.get('cmdline', '')}".lower().replace("\\", "/")
        # A path segment or a bare word, never an incidental substring:
        # `kanban` must not be found inside `my-kanban-fork`.
        return re.search(rf"""(^|[\s"'/]){re.escape(stem)}([\s"'/.]|$)""", text) is not None

    @staticmethod
    def matches_service(process: dict | None, service: dict | None,
                        rivals: Iterable[dict] = ()) -> bool:
        """Every signal that identifies a process as this service without a
        record.

        The three of them lived inline in three places -- the monitor's state
        evaluation, ``Supervisor.is_running`` and ``Supervisor._owned_pids`` --
        and they had already drifted once. That matters more here than
        duplication usually does: a card reading "healthy" while Stop refuses
        because a different, weaker test was applied is the kind of
        inconsistency that makes a control surface untrustworthy, and keeping
        them in step by hand is exactly what this hub exists to stop asking of
        people.

        ``rivals`` are the other declared services. The project's path in the
        process settles it. A file or program name alone does not: two
        repositories that both declare ``python server.py`` each read the
        other's server as their own, and Stop on the idle one ended the busy
        one. So a name that another project's service matches too claims
        nothing. Entries sharing one path are variants of one project, not rivals.
        """
        if OwnershipResolver.owns(process, (service or {}).get("path")):
            return True
        command = OwnershipResolver.matches_command(process, service)
        if not command and not OwnershipResolver.matches_executable(process, service):
            return False
        return not any(OwnershipResolver._contests(process, service, rival, command) for rival in rivals)

    @staticmethod
    def _contests(process: dict, service: dict, rival: dict, command: bool) -> bool:
        """Does another project's service match this process at least as well as `service` does?

        A shared program name does not outweigh matching arguments (`command`).
        """
        if rival.get("id") == service.get("id"):
            return False
        mine, theirs = (os.path.normcase(os.path.normpath(str(item.get("path") or "")))
                        for item in (service, rival))
        if service.get("path") and mine == theirs:
            return False
        return (OwnershipResolver.owns(process, rival.get("path"))
                or OwnershipResolver.matches_command(process, rival)
                or (not command and OwnershipResolver.matches_executable(process, rival)))

    # ---- container operations ------------------------------------------

    @staticmethod
    def container_target(service: dict | None) -> tuple[str, str] | None:
        """The (engine, container name) a manifest starts, or None if it
        starts none.

        ``podman start -a my-database`` and
        ``docker run --name x ...`` are the two shapes that occur. ``--name``
        is read where present; otherwise the name is the last bare argument,
        which is where every ``start``/``stop`` form puts it. A subcommand that
        takes no container -- ``compose up`` -- yields the wrong word here
        rather than nothing, and that is deliberate: the caller verifies the
        name against what the engine actually publishes, so a wrong guess fails
        closed instead of needing a subcommand table that would go stale with
        the next release.
        """
        if not service:
            return None
        stem = OwnershipResolver.executable_stem(service.get("executable"))
        if stem not in CONTAINER_RUNTIMES:
            return None
        args = [str(item) for item in (service.get("args") or [])]
        for index, token in enumerate(args):
            if token == "--name" and index + 1 < len(args):
                return stem, args[index + 1]
            if token.startswith("--name="):
                return stem, token.split("=", 1)[1]
        bare = [token for token in args if not token.startswith("-")]
        # The first bare argument is the subcommand, so a name needs a second.
        return (stem, bare[-1]) if len(bare) > 1 else None

    @staticmethod
    def container_host_ports(engine: str) -> dict[int, set[str]] | None:
        """Map of {host port: {container names}} for one engine, or None on
        failure.

        None rather than an empty map when the query fails, for the same reason
        ``listening_sockets`` does it: an engine that could not be read is not
        an engine running nothing, and treating it as one would report a healthy
        container as a stranger holding its own port.
        """
        cached = OwnershipResolver._container_ports.get(engine)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        output = SocketProbe._run([engine, "ps", "--format", "{{.Names}}\t{{.Ports}}"],
                                  CONTAINER_TIMEOUT)
        if output is None:
            return None
        index: dict[int, set[str]] = {}
        for line in output.splitlines():
            name, _, ports = line.partition("\t")
            name = name.strip().lower()
            if not name:
                continue
            for port in CONTAINER_HOST_PORT.findall(ports):
                index.setdefault(int(port), set()).add(name)
        OwnershipResolver._container_ports[engine] = (time.monotonic() + CONTAINER_CACHE_SECONDS, index)
        return index

    @staticmethod
    def matches_container(service: dict | None) -> bool:
        """Is this service's own container the thing publishing its declared
        port?

        The fifth ownership signal, and the only one that does not look at a
        process, because on Windows there is no process to look at. A container
        engine runs its workload inside a VM and publishes the port through a
        relay -- WSL's own ``wslrelay.exe`` for podman and Docker's WSL2
        backend -- whose command line is ``--mode 1 --vm-id {...}``. It names
        no project, no program and no container, so ``owns``,
        ``matches_command`` and ``matches_executable`` all fail on it by
        construction, and a database in a container reported ``occupied`` for as
        long as it ran. The engine itself is the only thing that knows, so it
        is asked.

        Deliberately kept out of ``matches_service``, which is also what Stop
        uses to choose PIDs to kill (``Supervisor._owned_pids``). Recognising
        the relay as this service would make Stop terminate the port relay for
        the whole WSL VM -- every container on the machine -- instead of one
        database. A container is identified here so the card tells the truth;
        stopping one is the engine's job, not a kill.
        """
        port = service.get("port") if service else None
        target = OwnershipResolver.container_target(service)
        if not port or not target:
            return False
        engine, name = target
        published = OwnershipResolver.container_host_ports(engine)
        return bool(published) and name.lower() in published.get(int(port), set())

    @staticmethod
    def stop_container(service: dict | None) -> bool | None:
        """Ask the engine to stop this service's container.

        None when the service is not container-backed, so the caller can tell
        "this is not my job" from "I tried and it failed". True when the engine
        reports the container stopped.

        This exists because stopping a container is not a kill, and treating it
        as one is how the WSL port relay once got terminated. The
        Windows-side process holding the port belongs to WSL and serves every
        container on the machine; the workload it forwards to lives in a VM
        where no PID on this side reaches it. The engine is the only thing that
        can stop it, exactly as it was the only thing that could recognise it.
        """
        target = OwnershipResolver.container_target(service)
        if not target:
            return None
        engine, name = target
        OwnershipResolver._container_ports.pop(engine, None)  # the port index is about to be wrong
        return SocketProbe._run([engine, "stop", name], CONTAINER_STOP_TIMEOUT) is not None

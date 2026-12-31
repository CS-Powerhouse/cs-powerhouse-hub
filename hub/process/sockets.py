"""TCP socket probing for the runtime monitor.

Answers the first question in the runtime probe sequence: is the port bound
at all? One ``netstat`` sweep answers this for the whole band at once --
never one call per service. Also handles the Windows ephemeral-range
reservation check and LAN host resolution.
"""

from __future__ import annotations

import re
import socket
import subprocess

from sturdykit.quiet import NO_WINDOW

# Generous: without a -p filter netstat enumerates every connection, not just
# listeners, which on a busy machine is thousands of rows.
NETSTAT_TIMEOUT: int = 20

# Two rows the pattern reads, as netstat prints them:
#     TCP    127.0.0.1:8000     0.0.0.0:0    LISTENING    12345
#     TCP    [::1]:8002         [::]:0       LISTENING    42472
# A listener is told by its far end, which is nobody. The state is a word in the
# language of Windows ("ABHÖREN" in German, two words in French), so it is not read.
LISTENING = re.compile(
    r"^[ \t]*TCP[ \t]+(\S+?):(\d{1,5})[ \t]+(?:0\.0\.0\.0|\[::\]):0[ \t]+(?:\S[^\n]*?[ \t]+)?(\d+)[ \t]*$",
    re.MULTILINE,
)
#: Any TCP row at all: what tells a table this can read from output it cannot.
TCP_ROW = re.compile(r"^[ \t]*TCP[ \t]+\S+:\d{1,5}[ \t]+\S+:\d{1,5}[ \t]+[^\n]*\d[ \t]*$", re.MULTILINE)

# Bind addresses that accept connections from off this machine. Everything
# else is loopback or a specific interface.
ANY_ADDRESS: set[str] = {"0.0.0.0", "[::]", "::"}

#: Both loopbacks: `localhost` binds ::1 first on modern Windows (see below).
LOOPBACKS: tuple[tuple[str, int], ...] = (("127.0.0.1", socket.AF_INET), ("::1", socket.AF_INET6))
CONNECT_TIMEOUT_SECONDS: float = 0.2


class SocketProbe:
    """Reads what is listening on this machine's TCP ports.

    Wraps the ``netstat -ano`` sweep and the Windows ephemeral-range
    reservation check. Stateless -- each call re-reads the machine.
    """

    @staticmethod
    def _run(command: list[str], timeout: int, require_success: bool = True) -> str | None:
        """Run a command, returning its output, or None if it could not run.

        None and "" mean different things and must not be conflated: an empty
        string is a command that ran and found nothing, while None is a command
        that timed out or failed. Treating the second as the first is how a slow
        netstat turns into "every service is stopped".

        A non-zero exit counts as "could not run", and the output it produced is
        discarded rather than parsed. This is the quieter half of the same fault:
        a command that failed part-way through still has whatever it managed to
        print on stdout, and for a flat dump like ``netstat -ano`` that reads as a
        complete sweep with some rows simply absent -- a bound port that looks
        free, which is exactly the reading the supervisor must never see.

        ``require_success=False`` is for a command whose output carries its own
        completeness check. The process queries emit JSON that either parses or
        does not, and PowerShell can exit non-zero over an incidental error --
        a PID that went away mid-query -- while the object it printed is sound.
        Discarding that would turn a readable machine into an unreadable one,
        which has its own costs upstream.
        """
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=timeout,
                # Named, not the locale's cp1252: a process whose command line
                # holds a byte cp1252 cannot decode (0x81, 0x90...) raised
                # UnicodeDecodeError past this handler and failed every tick.
                encoding="utf-8", errors="replace",
                creationflags=NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if require_success and result.returncode != 0:
            return None
        return result.stdout or ""

    @staticmethod
    def listening_sockets() -> dict[int, dict] | None:
        """Map of {port: {pid, address, pids}} for every listening TCP socket,
        or None.

        None too for output with no TCP row in it: a table that cannot be read
        is not a machine with nothing listening.

        None rather than an empty map when the sweep itself fails. Every caller
        treats an empty map as "nothing is running", which for a failed sweep
        would mean reporting every service as stopped -- and, worse,
        treating supervised services as having crashed. A reading we could not
        take is not a reading of zero.
        """
        # No "-p TCP": that filter lists IPv4 only, so anything bound to ::1 is
        # invisible -- and `localhost` resolves to ::1 first on modern Windows,
        # which is how PHP's built-in server binds. Plain netstat reports both
        # families, labelling each "TCP"; UDP rows are excluded by the pattern
        # rather than by the flag.
        output = SocketProbe._run(["netstat", "-ano"], NETSTAT_TIMEOUT)
        if output is None or (output.strip() and not TCP_ROW.search(output)):
            return None
        found: dict[int, dict] = {}
        for address, port, pid in LISTENING.findall(output):
            try:
                number, owner = int(port), int(pid)
            except ValueError:
                continue
            # `pids` keeps every holder, not just the first. One port can carry
            # several listening sockets -- a reloader and the worker it spawned,
            # or a process that died leaving a child holding an inherited handle
            # -- and collapsing them to one hid exactly the case that made a
            # restart start a process which could never bind.
            entry = found.setdefault(number, {"pid": owner, "address": address, "pids": []})
            if owner not in entry["pids"]:
                entry["pids"].append(owner)
        return found

    @staticmethod
    def listening_ports() -> dict[int, int] | None:
        """Map of {port: pid}, or None on failure -- the common case.

        Keeps the address out of the way for the many callers that only need to
        know whether a port is taken and by whom.
        """
        sockets = SocketProbe.listening_sockets()
        if sockets is None:
            return None
        return {port: item["pid"] for port, item in sockets.items()}

    @staticmethod
    def accepts_locally(port: int) -> bool:
        """Does something accept a connection on this port over either loopback?

        Microseconds, against a netstat sweep's seconds: the cheap answer for a
        caller polling one port. False says only that nothing answered on
        loopback -- a service bound to one other interface needs the sweep.
        """
        for host, family in LOOPBACKS:
            try:
                with socket.socket(family, socket.SOCK_STREAM) as probe:
                    probe.settimeout(CONNECT_TIMEOUT_SECONDS)
                    if probe.connect_ex((host, port)) == 0:
                        return True
            except OSError:
                continue
        return False

    @staticmethod
    def reachable_off_machine(address: str | None) -> bool:
        """Does this bind address accept connections from other devices?"""
        return str(address or "").strip() in ANY_ADDRESS

    @staticmethod
    def lan_host() -> str | None:
        """This machine's address on the local network, or None.

        Resolved fresh each time rather than recorded in a manifest: it comes
        from DHCP and will change, and a hard-coded address in a config file is
        a bug waiting for the router to reboot.
        """
        try:
            name = socket.gethostname()
            address = socket.gethostbyname(name)
        except OSError:
            return None
        return None if address.startswith("127.") else address

    @staticmethod
    def excluded_port_ranges() -> list[tuple[int, int]] | None:
        """Port ranges Windows has been told not to hand out, or None if
        unknown."""
        output = SocketProbe._run(
            ["netsh", "int", "ipv4", "show", "excludedportrange", "protocol=tcp"],
            NETSTAT_TIMEOUT,
        )
        if output is None:
            return None
        ranges: list[tuple[int, int]] = []
        for line in output.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                ranges.append((int(parts[0]), int(parts[1])))
        return ranges

    @staticmethod
    def band_is_reserved(low: int, high: int) -> bool:
        """Is the whole band excluded from Windows' dynamic pool?

        Checked rather than assumed, so the startup warning can stop once the
        reservation is actually in place. Advice that keeps repeating after it
        has been acted on is advice that stops being read -- the same reason
        every panel in this application clears itself.

        Unknown (the query failed) is treated as reserved: nagging on the
        strength of a check that did not run is worse than staying quiet.
        """
        ranges = SocketProbe.excluded_port_ranges()
        if ranges is None:
            return True
        return any(start <= low and end >= high for start, end in ranges)

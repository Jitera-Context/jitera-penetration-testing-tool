"""The asset list a scan is given (Jitera fork).

``JITERA_PENTEST_ASSET_FILE`` names an OpenAPI 3.1 file of the target's entry
points: every API, screen and webhook receiver, one operation each, whose
``operationId`` is that entry point's name everywhere in the test. An AsyncAPI
3.0 file of its websocket channels may sit beside it (``asyncapi.yaml``): a
channel is named by its key under ``channels``, as the AI Controller's asset
list names it, and ``<channel>_<action>`` (the id of an AsyncAPI operation on
it) is taken for that name. The AI Controller builds both before the test
starts (its asset step), so the scan does not map the code itself.

Under the Jitera profile a coverage row's ``surface`` is then an operationId
from the list, or, for anything the run reached that the list does not hold,
its own method and path, URL or host. A path the list does hold is refused
with the operationId to use, so one entry point never shows under two names.
A bare host is taken only when it is the target's: a host of the list's
servers or title (the target), one of the scan's targets, or a subdomain of
one; a dotted word such as ``session.py`` is not a host. A check of the code
alone (a secrets or dependency pass, a finding in a file) is keyed by its
repository file, ``<repository>/<path>``.
"""

from __future__ import annotations

import difflib
import logging
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import yaml


if TYPE_CHECKING:
    from collections.abc import Collection


logger = logging.getLogger(__name__)

ASSET_FILE_VAR = "JITERA_PENTEST_ASSET_FILE"
ASYNCAPI_FILE_NAME = "asyncapi.yaml"
# The largest asset file read: the asset step lists at most 20,000 operations.
MAX_ASSET_FILE_BYTES = 32 * 1024 * 1024
# How many operations a refusal suggests.
CLOSEST_LIMIT = 5

_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
_REACHED = re.compile(
    r"^(?:(?P<method>GET|PUT|POST|DELETE|OPTIONS|HEAD|PATCH|TRACE|CONNECT)\s+)?"
    r"(?P<target>(?:[a-z][a-z0-9+.-]*://\S+)|/\S*)$",
    re.IGNORECASE,
)
_HOST = re.compile(r"^(?=[^/\s]*\.)[A-Za-z0-9.-]+(?::\d{1,5})?$")
_PARAMETER = re.compile(r"(\{[^}/]*\})")
# A repository file: a relative path of at least two segments (the repository's
# folder first), optionally with a line or a line range.
_FILE = re.compile(
    r"^(?!.*(?:^|/)\.\.(?:/|:|$))(?:\./)?(?:[\w.@+~-]+/)+[\w.@+~-]+(?::\d+(?:-\d+)?)?$"
)


@dataclass(frozen=True)
class Operation:
    """One entry point of the list: an OpenAPI operation, or an AsyncAPI one
    (``method`` empty, ``path`` the channel's address)."""

    operation_id: str
    method: str
    path: str
    hosts: tuple[str, ...]

    @property
    def label(self) -> str:
        return f"{self.operation_id} ({f'{self.method} ' if self.method else ''}{self.path})"


@dataclass(frozen=True)
class AssetMap:
    path: Path
    operations: dict[str, Operation]
    # Other names of an operation: a websocket channel's AsyncAPI operation ids.
    aliases: dict[str, str] = field(default_factory=dict)
    # The target's hosts the list names: its servers' hosts and its title.
    hosts: frozenset[str] = frozenset()
    # The operations of each path, built once: a path without parameters by the
    # path itself, a path template compiled once and kept with the others that
    # have as many segments (find_path runs for every surface the run reached).
    _literal: dict[str, list[Operation]] = field(init=False, repr=False, compare=False)
    _templates: dict[int, list[tuple[re.Pattern[str], list[Operation]]]] = field(
        init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        by_path: dict[str, list[Operation]] = {}
        for operation in self.operations.values():
            by_path.setdefault(_trimmed(operation.path), []).append(operation)
        literal: dict[str, list[Operation]] = {}
        templates: dict[int, list[tuple[re.Pattern[str], list[Operation]]]] = {}
        for path, operations in by_path.items():
            if _PARAMETER.search(path):
                templates.setdefault(path.count("/"), []).append((_template(path), operations))
            else:
                literal[path] = operations
        object.__setattr__(self, "_literal", literal)
        object.__setattr__(self, "_templates", templates)

    def is_target_host(self, host: str, targets: Collection[str] = ()) -> bool:
        """Whether a bare ``host[:port]`` is the target's: a host of the list or one
        of the scan's ``targets``, or a subdomain of one."""
        name = host.split(":", 1)[0].rstrip(".").lower()
        return any(name == known or name.endswith(f".{known}") for known in (*self.hosts, *targets))

    def name_of(self, text: str) -> str | None:
        """The operationId ``text`` names: an operationId of the list or an alias of
        one, in any case when only one matches; ``None`` for anything else."""
        if text in self.operations:
            return text
        if text in self.aliases:
            return self.aliases[text]
        folded = text.lower()
        named = {operation_id for operation_id in self.operations if operation_id.lower() == folded}
        named |= {target for alias, target in self.aliases.items() if alias.lower() == folded}
        return named.pop() if len(named) == 1 else None

    def find_path(self, method: str, target: str) -> list[Operation]:
        """The operations a reached ``[method] path-or-URL`` is, best first."""
        parts = urlsplit(target)
        host = (parts.hostname or "").lower() if parts.scheme else ""
        path = _trimmed(
            (parts.path if parts.scheme else target.split("?", 1)[0].split("#", 1)[0]) or "/"
        )
        candidates = list(self._literal.get(path, ()))
        for pattern, operations in self._templates.get(path.count("/"), ()):
            if pattern.match(path):
                candidates.extend(operations)
        return [
            operation
            for operation in candidates
            if not (method and operation.method and method != operation.method)
            and not (host and operation.hosts and host not in operation.hosts)
        ]

    def closest(self, surface: str, limit: int = CLOSEST_LIMIT) -> list[Operation]:
        """The operations whose id, method and path share the most with ``surface``."""
        words = set(_words(surface))
        scored: list[tuple[float, str]] = []
        for operation in self.operations.values():
            own = set(_words(f"{operation.operation_id} {operation.method} {operation.path}"))
            shared = len(words & own)
            ratio = difflib.SequenceMatcher(
                None, surface.lower(), operation.operation_id.lower()
            ).ratio()
            if shared or ratio >= 0.6:
                scored.append((shared + ratio, operation.operation_id))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [self.operations[operation_id] for _, operation_id in scored[:limit]]


def _words(text: str) -> list[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return [word for word in re.findall(r"[a-z0-9]+", spaced.lower()) if len(word) > 1]


def _trimmed(path: str) -> str:
    return path.rstrip("/") if len(path) > 1 else path


def _template(trimmed: str) -> re.Pattern[str]:
    """A trimmed path template as a pattern: a parameter is one segment."""
    pattern = "".join(
        "[^/]+" if part.startswith("{") else re.escape(part) for part in _PARAMETER.split(trimmed)
    )
    return re.compile(f"^{pattern}$")


def _hosts(servers: Any) -> tuple[str, ...]:
    hosts: list[str] = []
    for server in servers if isinstance(servers, list) else []:
        url = server.get("url") if isinstance(server, dict) else None
        if isinstance(url, str) and (host := urlsplit(url).hostname):
            hosts.append(host.lower())
    return tuple(hosts)


def _read_yaml(path: Path) -> dict[str, Any] | None:
    try:
        if path.stat().st_size > MAX_ASSET_FILE_BYTES:
            logger.warning(
                "asset file %s is larger than %d bytes; not read", path, MAX_ASSET_FILE_BYTES
            )
            return None
        # A safe loader: the C one where PyYAML has it.
        loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=loader)  # noqa: S506  # nosec B506
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        logger.warning("asset file %s is unreadable", path, exc_info=True)
        return None
    return data if isinstance(data, dict) else None


def _openapi_operations(document: dict[str, Any]) -> dict[str, Operation]:
    top_hosts = _hosts(document.get("servers"))
    operations: dict[str, Operation] = {}
    paths = document.get("paths")
    for path, item in (paths if isinstance(paths, dict) else {}).items():
        if not isinstance(path, str) or not isinstance(item, dict):
            continue
        path_hosts = _hosts(item.get("servers")) or top_hosts
        for method in _METHODS:
            operation = item.get(method)
            if not isinstance(operation, dict):
                continue
            operation_id = operation.get("operationId")
            if isinstance(operation_id, str) and operation_id:
                hosts = _hosts(operation.get("servers")) or path_hosts
                operations[operation_id] = Operation(operation_id, method.upper(), path, hosts)
    return operations


def _asyncapi_channels(document: dict[str, Any]) -> tuple[dict[str, Operation], dict[str, str]]:
    """Each websocket channel, keyed by its ``channels`` key, and the other names
    of each: ``<channel>_send``, ``<channel>_receive`` and the id of every
    AsyncAPI operation on it."""
    raw_channels = document.get("channels")
    channels: dict[str, Operation] = {}
    aliases: dict[str, str] = {}
    for name, channel in (raw_channels if isinstance(raw_channels, dict) else {}).items():
        address = channel.get("address") if isinstance(channel, dict) else None
        if isinstance(name, str) and name and isinstance(address, str) and address:
            channels[name] = Operation(name, "", address, ())
            aliases.update({f"{name}_{action}": name for action in ("send", "receive")})
    raw = document.get("operations")
    for operation_id, operation in (raw if isinstance(raw, dict) else {}).items():
        if not isinstance(operation_id, str) or not isinstance(operation, dict):
            continue
        ref = operation.get("channel")
        ref = ref.get("$ref") if isinstance(ref, dict) else None
        name = ref.rsplit("/", 1)[-1] if isinstance(ref, str) else ""
        if name in channels:
            aliases[operation_id] = name
    return channels, aliases


# One version of the file is kept: an older one is never read again.
@lru_cache(maxsize=1)
def _load(path: str, _mtime_ns: int, _size: int) -> AssetMap | None:
    document = _read_yaml(Path(path))
    if document is None or not str(document.get("openapi", "")).startswith("3"):
        logger.warning(
            "asset file %s is not an OpenAPI 3 document; the scan has no asset list", path
        )
        return None
    operations = _openapi_operations(document)
    aliases: dict[str, str] = {}
    hosts = {host for operation in operations.values() for host in operation.hosts}
    hosts.update(_hosts(document.get("servers")))
    info = document.get("info")
    title = info.get("title") if isinstance(info, dict) else None
    if isinstance(title, str) and _HOST.match(title.strip()):
        hosts.add(title.strip().split(":", 1)[0].lower())
    sibling = Path(path).with_name(ASYNCAPI_FILE_NAME)
    if sibling.is_file():
        asyncapi = _read_yaml(sibling)
        if asyncapi is not None:
            servers = asyncapi.get("servers")
            for server in (servers if isinstance(servers, dict) else {}).values():
                host = server.get("host") if isinstance(server, dict) else None
                if isinstance(host, str) and host:
                    hosts.add(host.split(":", 1)[0].lower())
            channels, channel_aliases = _asyncapi_channels(asyncapi)
            for name, channel in channels.items():
                operations.setdefault(name, channel)
            aliases = {
                alias: name
                for alias, name in channel_aliases.items()
                if alias not in operations and operations[name] is channels[name]
            }
    logger.info("asset list %s: %d operation(s)", path, len(operations))
    return AssetMap(Path(path), operations, aliases, frozenset(hosts))


def asset_file() -> Path | None:
    """The asset file ``JITERA_PENTEST_ASSET_FILE`` names, when it is a readable file."""
    value = os.environ.get(ASSET_FILE_VAR, "").strip()
    if not value:
        return None
    path = Path(value)
    return path if path.is_file() and os.access(path, os.R_OK) else None


def load_asset_map() -> AssetMap | None:
    """The scan's asset list, read once per version of the file; ``None`` without one."""
    path = asset_file()
    if path is None:
        return None
    try:
        stat = path.stat()
    except OSError:
        return None
    return _load(str(path), stat.st_mtime_ns, stat.st_size)


def _listed_error(assets: AssetMap, text: str, method: str, target: str) -> str | None:
    """Why a reached ``[method] path-or-URL`` the list holds is refused; ``None``
    for one it does not hold."""
    listed = assets.find_path(method, target)
    if not listed:
        return None
    if len(listed) == 1:
        return (
            f"surface {text!r} is {listed[0].label} in the asset list. Record it by its "
            f"operationId: surface={listed[0].operation_id!r}."
        )
    return (
        f"surface {text!r} is in the asset list as "
        f"{', '.join(op.label for op in listed[:CLOSEST_LIMIT])}. Record each operation "
        "you tested by its operationId."
    )


def surface_key(
    assets: AssetMap, surface: str, targets: Collection[str] = ()
) -> tuple[str, str | None]:
    """The surface a coverage row is keyed by when the scan has an asset list,
    or the error that refuses it. ``targets`` are the hosts of the scan's targets."""
    text = surface.strip()
    named = assets.name_of(text)
    if named is not None:
        return named, None
    reached = _REACHED.match(text)
    if reached:
        method = (reached.group("method") or "").upper()
        return text, _listed_error(assets, text, method, reached.group("target"))
    host_like = _HOST.match(text) is not None
    if host_like and assets.is_target_host(text, targets):
        return text, None
    if _FILE.match(text):
        return text, _file_error(assets, text, targets)
    closest = assets.closest(text)
    hint = f" The closest operations: {', '.join(op.label for op in closest)}." if closest else ""
    if host_like:
        known = sorted({*assets.hosts, *targets})[:CLOSEST_LIMIT]
        hint = (
            f" As a host it is not the target's ({', '.join(known) or 'none known'}) nor a "
            f"subdomain of one.{hint}"
        )
    return text, (
        f"surface {text!r} is neither an operationId of the asset list "
        f"({assets.path.name}) nor something the run reached. Name an operation by its "
        "operationId, anything the list does not hold by its method and path (or URL, or "
        "host of the target), and a check of the code alone by its repository file "
        f"(<repository>/<path>).{hint}"
    )


def _file_error(assets: AssetMap, text: str, targets: Collection[str]) -> str | None:
    """Why a repository-file-shaped surface is refused: it is a listed entry point
    written without its leading slash, or a URL without its scheme. ``None`` for a
    repository file."""
    first = text.removeprefix("./").split("/", 1)[0]
    if _HOST.match(first) and assets.is_target_host(first, targets):
        return _listed_error(assets, text, "", f"https://{text}")
    return _listed_error(assets, text, "", "/" + text.removeprefix("./").split(":", 1)[0])

"""Caido is off unless JITERA_PENTEST_CAIDO=true (strix/jitera/caido.py)."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from strix.jitera import brand, caido
from strix.jitera.bootstrap import prepare_environment
from strix.runtime import session_manager
from strix.runtime.backends import _BACKENDS, _BIND_MOUNT_BACKENDS, register_backend
from strix.runtime.caido_handle import CaidoBootstrapHandle
from strix.tools.reporting.tool import _verify_http_exchange_ids


if TYPE_CHECKING:
    from collections.abc import Iterator


_PROXY_KEYS = {"http_proxy", "https_proxy", "ALL_PROXY", "NO_PROXY"}


@pytest.mark.parametrize(
    ("env", "on"),
    [({}, False), ({"JITERA_PENTEST_CAIDO": "true"}, True), ({"JITERA_PENTEST_CAIDO": "0"}, False)],
)
def test_jitera_pentest_runs_without_caido_unless_asked(
    env: dict[str, str], on: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    prepare_environment(env, brand.JITERA)
    monkeypatch.setenv(caido.CAIDO_VAR, env[caido.CAIDO_VAR])
    assert caido.enabled() is on


def test_upstream_strix_keeps_caido(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(caido.CAIDO_VAR, raising=False)
    assert caido.enabled() is True


@dataclass
class _Result:
    exit_code: int = 0
    stdout: bytes = b""
    stderr: bytes = b""

    def ok(self) -> bool:
        return self.exit_code == 0


@dataclass
class _State:
    manifest: Any = None
    session_id: str = "00000000-0000-4000-8000-00000000ca1d"

    def model_copy(self, *, update: dict[str, Any]) -> _State:
        return _State(manifest=update.get("manifest", self.manifest))


@dataclass
class _Session:
    result: _Result
    state: _State = field(default_factory=_State)
    execs: list[tuple[str, ...]] = field(default_factory=list)

    async def running(self) -> bool:
        return True

    async def resolve_exposed_port(self, _port: int) -> Any:
        return SimpleNamespace(host="127.0.0.1", port=8080, tls=False)

    async def exec(self, *argv: str, **_kw: Any) -> _Result:
        self.execs.append(argv)
        return self.result


@dataclass
class _Backend:
    result: _Result = field(default_factory=_Result)
    calls: list[dict[str, Any]] = field(default_factory=list)
    deleted: list[Any] = field(default_factory=list)
    bootstraps: int = 0
    session: Any = None

    async def __call__(self, **kwargs: Any) -> tuple[Any, Any]:
        self.calls.append(kwargs)
        self.session = _Session(self.result)
        return self, self.session

    async def delete(self, session: Any) -> None:
        self.deleted.append(session)

    @property
    def env(self) -> dict[str, Any]:
        return dict(self.calls[0]["manifest"].environment.value)


@pytest.fixture
def backend(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Iterator[_Backend]:
    name = f"caido-{request.node.name}"
    fake = _Backend()

    async def _bootstrap(*_args: Any, **_kwargs: Any) -> object:
        fake.bootstraps += 1
        return object()

    register_backend(name, fake, supports_bind_mounts=True)
    monkeypatch.setattr(session_manager, "bootstrap_caido", _bootstrap)
    monkeypatch.setattr(
        session_manager,
        "load_settings",
        lambda: SimpleNamespace(runtime=SimpleNamespace(backend=name)),
    )
    monkeypatch.setenv(caido.CAIDO_VAR, "false")
    yield fake
    _BACKENDS.pop(name, None)
    _BIND_MOUNT_BACKENDS.discard(name)


async def _create(scan_id: str, *, defer: bool = False) -> dict[str, Any]:
    return await session_manager.create_or_reuse(
        scan_id, image="img", local_sources=[], defer=defer
    )


@pytest.mark.parametrize("defer", [False, True])
async def test_off_nothing_talks_to_caido(backend: _Backend, defer: bool) -> None:
    try:
        bundle = await _create(f"caido-off-{defer}", defer=defer)
        await bundle["session"].exec("echo", "hi")

        assert bundle["caido_client"] is None
        assert backend.bootstraps == 0
        assert not _PROXY_KEYS & set(backend.env)
        assert backend.session.execs == [(caido._TAKE_OUT_SCRIPT,), ("echo", "hi")]
    finally:
        await session_manager.cleanup(f"caido-off-{defer}")


async def test_off_fails_loudly_if_the_proxy_stays(backend: _Backend) -> None:
    backend.result = _Result(exit_code=1)

    with pytest.raises(RuntimeError, match="JITERA_PENTEST_CAIDO=true"):
        await _create("caido-off-broken")

    assert backend.deleted == [backend.session]


async def test_on_is_upstream_strix(backend: _Backend, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(caido.CAIDO_VAR, "true")
    try:
        bundle = await _create("caido-on")
        assert isinstance(bundle["caido_client"], CaidoBootstrapHandle)
        await bundle["caido_client"].get()

        assert backend.bootstraps == 1
        assert set(backend.env) >= _PROXY_KEYS
        assert backend.session.execs == []
    finally:
        await session_manager.cleanup("caido-on")


async def test_off_findings_are_still_filed() -> None:
    ctx = SimpleNamespace(context={"caido_client": None})
    ids, errors, _warning = await _verify_http_exchange_ids(ctx, ["7"])  # type: ignore[arg-type]
    assert (ids, errors) == (["7"], [])

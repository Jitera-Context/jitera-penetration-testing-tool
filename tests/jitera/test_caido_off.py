"""Caido is off by default in jitera-pentest.

The host never talks to Caido, the sandbox gets no proxy settings, and the
image's own proxy wiring is removed once the sandbox is up, so the agent's
traffic goes straight to the target. ``JITERA_PENTEST_CAIDO=true`` restores
upstream's behaviour, which is also what a run without our bootstrap gets.
"""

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
from strix.tools.proxy.tools import _ctx_client
from strix.tools.reporting.tool import _verify_http_exchange_ids


if TYPE_CHECKING:
    import io
    from collections.abc import Iterator
    from pathlib import Path


_PROXY_KEYS = {"http_proxy", "https_proxy", "ALL_PROXY", "NO_PROXY"}


# --- the switch ---------------------------------------------------------------


def test_unset_means_upstream_strix_which_keeps_caido() -> None:
    assert caido.enabled({}) is True


@pytest.mark.parametrize("value", ["false", "0", "no", "off", "", " False "])
def test_false_values_turn_it_off(value: str) -> None:
    assert caido.enabled({caido.CAIDO_VAR: value}) is False


@pytest.mark.parametrize("value", ["true", "1", "yes", "on", "TRUE"])
def test_true_values_keep_it_on(value: str) -> None:
    assert caido.enabled({caido.CAIDO_VAR: value}) is True


def test_a_jitera_pentest_run_has_caido_off_by_default() -> None:
    env: dict[str, str] = {}
    prepare_environment(env, brand.JITERA)
    assert caido.enabled(env) is False


def test_jitera_pentest_caido_brings_it_back() -> None:
    env = {"JITERA_PENTEST_CAIDO": "true"}
    prepare_environment(env, brand.JITERA)
    assert caido.enabled(env) is True


# --- the sandbox ---------------------------------------------------------------


@dataclass
class _ExecResult:
    exit_code: int = 0
    stdout: bytes = b"caido-off\n"
    stderr: bytes = b""

    def ok(self) -> bool:
        return self.exit_code == 0


@dataclass
class _Endpoint:
    host: str = "127.0.0.1"
    port: int = 8080
    tls: bool = False


@dataclass
class _State:
    manifest: Any = None
    session_id: str = "00000000-0000-4000-8000-00000000ca1d"

    def model_copy(self, *, update: dict[str, Any]) -> _State:
        return _State(manifest=update.get("manifest", self.manifest))


class _Session:
    def __init__(self, exec_result: _ExecResult) -> None:
        self.state = _State()
        self.execs: list[tuple[str, ...]] = []
        self._exec_result = exec_result

    async def running(self) -> bool:
        return True

    async def resolve_exposed_port(self, _port: int) -> _Endpoint:
        return _Endpoint()

    async def exec(self, *argv: str, timeout: float | None = None, **_kw: Any) -> _ExecResult:
        del timeout
        self.execs.append(argv)
        return self._exec_result

    async def write(self, path: Path, data: io.IOBase, **_kw: Any) -> None:
        del path, data


class _Client:
    def __init__(self) -> None:
        self.deleted: list[Any] = []

    async def delete(self, session: Any) -> None:
        self.deleted.append(session)


@dataclass
class _Backend:
    exec_result: _ExecResult = field(default_factory=_ExecResult)
    calls: list[dict[str, Any]] = field(default_factory=list)
    client: _Client = field(default_factory=_Client)
    session: _Session | None = None

    async def __call__(self, **kwargs: Any) -> tuple[Any, Any]:
        self.calls.append(kwargs)
        self.session = _Session(self.exec_result)
        return self.client, self.session


@dataclass
class _Sandbox:
    backend: _Backend
    bootstraps: list[Any]


@pytest.fixture
def sandbox(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Iterator[_Sandbox]:
    name = f"caido-off-{request.node.name}"
    backend = _Backend()
    bootstraps: list[Any] = []

    async def _bootstrap(session: Any, **_kwargs: Any) -> object:
        bootstraps.append(session)
        return object()

    register_backend(name, backend, supports_bind_mounts=True)
    monkeypatch.setattr(session_manager, "bootstrap_caido", _bootstrap)
    monkeypatch.setattr(
        session_manager,
        "load_settings",
        lambda: SimpleNamespace(runtime=SimpleNamespace(backend=name)),
    )
    yield _Sandbox(backend, bootstraps)
    _BACKENDS.pop(name, None)
    _BIND_MOUNT_BACKENDS.discard(name)


def _off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(caido.CAIDO_VAR, "false")


async def _create(scan_id: str, *, defer: bool = False) -> dict[str, Any]:
    return await session_manager.create_or_reuse(
        scan_id, image="img", local_sources=[], defer=defer
    )


async def test_off_the_host_never_talks_to_caido(
    sandbox: _Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    _off(monkeypatch)
    try:
        bundle = await _create("caido-off-direct")

        assert bundle["caido_client"] is None
        assert sandbox.bootstraps == []
        (call,) = sandbox.backend.calls
        assert call["exposed_ports"] == ()
        assert not _PROXY_KEYS & set(call["manifest"].environment.value)
        assert sandbox.backend.session is not None
        assert sandbox.backend.session.execs == [(caido._TAKE_OUT_SCRIPT,)]
    finally:
        await session_manager.cleanup("caido-off-direct")
    assert sandbox.backend.client.deleted == [sandbox.backend.session]


async def test_off_a_deferred_sandbox_is_cleared_before_first_use(
    sandbox: _Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    _off(monkeypatch)
    try:
        bundle = await _create("caido-off-deferred", defer=True)
        assert bundle["caido_client"] is None

        await bundle["session"].exec("echo", "hi")

        assert sandbox.backend.session is not None
        assert sandbox.backend.session.execs == [(caido._TAKE_OUT_SCRIPT,), ("echo", "hi")]
        assert sandbox.bootstraps == []
        assert sandbox.backend.calls[0]["exposed_ports"] == ()
    finally:
        await session_manager.cleanup("caido-off-deferred")


async def test_a_sandbox_that_keeps_the_proxy_settings_fails_loudly(
    sandbox: _Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    _off(monkeypatch)
    sandbox.backend.exec_result = _ExecResult(
        exit_code=1, stdout=b"", stderr=b"a login shell still gets proxy settings"
    )

    with pytest.raises(RuntimeError) as failure:
        await _create("caido-off-broken")

    assert "still gets proxy settings" in str(failure.value)
    assert "JITERA_PENTEST_CAIDO=true" in str(failure.value)
    assert sandbox.backend.client.deleted == [sandbox.backend.session]
    assert "caido-off-broken" not in session_manager._SESSION_CACHE


async def test_on_is_upstream_strix(sandbox: _Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(caido.CAIDO_VAR, "true")
    try:
        bundle = await _create("caido-on")

        assert isinstance(bundle["caido_client"], CaidoBootstrapHandle)
        await bundle["caido_client"].get()
        assert len(sandbox.bootstraps) == 1
        (call,) = sandbox.backend.calls
        assert call["exposed_ports"] == (48080,)
        assert set(call["manifest"].environment.value) >= _PROXY_KEYS
        assert sandbox.backend.session is not None
        assert sandbox.backend.session.execs == []
    finally:
        await session_manager.cleanup("caido-on")


# --- what the agent sees -------------------------------------------------------


def _ctx() -> Any:
    return SimpleNamespace(context={"caido_client": None})


async def test_proxy_tools_take_their_client_unavailable_path() -> None:
    assert await _ctx_client(_ctx()) is None


async def test_a_finding_with_exchange_ids_is_still_filed() -> None:
    ids, errors, warning = await _verify_http_exchange_ids(_ctx(), ["7"])

    assert ids == ["7"]
    assert errors == []
    assert warning is not None

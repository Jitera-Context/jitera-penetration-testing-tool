"""The sandbox's Caido never reaches Caido's cloud; it still proxies and records locally."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from strix.runtime.docker_client import StrixDockerSandboxClient


async def _create_kwargs() -> dict[str, Any]:
    client = StrixDockerSandboxClient.__new__(StrixDockerSandboxClient)
    client.docker_client = MagicMock()
    client.image_exists = lambda _image: True  # type: ignore[method-assign]
    await client._create_container("ghcr.io/usestrix/strix-sandbox:1.4.1")
    kwargs: dict[str, Any] = client.docker_client.containers.create.call_args.kwargs
    return kwargs


@pytest.mark.asyncio
async def test_caido_cloud_hosts_are_unreachable_from_the_sandbox() -> None:
    extra_hosts = (await _create_kwargs())["extra_hosts"]
    assert extra_hosts["api.caido.io"] == "127.0.0.1"
    assert extra_hosts["sync.caido.io"] == "127.0.0.1"


@pytest.mark.asyncio
async def test_the_host_stays_reachable() -> None:
    assert (await _create_kwargs())["extra_hosts"]["host.docker.internal"] == "host-gateway"

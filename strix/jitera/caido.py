"""Caido is off unless JITERA_PENTEST_CAIDO=true.

Off, nothing talks to Caido: the host skips its setup and the sandbox's proxy
settings are removed, so agent traffic goes straight to the target. Both are
needed, because Caido without the host's setup answers every request with a 500.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from agents.sandbox.session import BaseSandboxSession


CAIDO_VAR = "STRIX_CAIDO"

# The image's entrypoint starts Caido and writes the proxy settings, then execs
# the keep-alive: wait for that, undo it, and check a login shell (which agent
# commands run in) has no proxy left.
_TAKE_OUT_SCRIPT = r"""
for _ in $(seq 300); do pgrep -fx 'tail -f /dev/null' >/dev/null && break; sleep 1; done
sudo rm -f /etc/profile.d/proxy.sh
sudo sed -i '/proxy/Id' /etc/environment /etc/wgetrc
sed -i '/proxy\.sh/d' ~/.bashrc ~/.zshrc
pkill -f '[c]aido-cli --listen'
! env -i HOME="$HOME" PATH="$PATH" sh -lc env | grep -qi 'proxy='
"""


def enabled() -> bool:
    """Off only when a jitera-pentest run leaves STRIX_CAIDO at its false default."""
    return os.environ.get(CAIDO_VAR, "true").strip().lower() not in {"", "0", "false", "no", "off"}


async def take_out_of_sandbox(session: BaseSandboxSession) -> None:
    result = await session.exec(_TAKE_OUT_SCRIPT, timeout=360)
    if not result.ok():
        msg = "Could not take Caido out of the sandbox; JITERA_PENTEST_CAIDO=true runs with it"
        raise RuntimeError(msg)

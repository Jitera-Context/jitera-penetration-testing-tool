"""Caido is off by default in jitera-pentest.

Upstream Strix runs the Caido proxy inside the sandbox, sets it up from the host
over its GraphQL API (guest login, a fresh project), and sends every HTTP(S)
request the agent makes through it. A jitera-pentest run does none of that
unless ``STRIX_CAIDO`` (``JITERA_PENTEST_CAIDO``) is set to a true value:

- the host never logs in to Caido, creates a project or queries it. The proxy
  tools and the report tool's exchange-id check take the path upstream already
  has for an unavailable client;
- the sandbox gets no proxy environment and Caido's port is not published;
- once the image's entrypoint has finished, the proxy settings it wrote are
  removed and caido-cli is stopped, so the agent's traffic goes straight to the
  target.

The sandbox image's entrypoint starts Caido unconditionally and exits if Caido
does not come up, so Caido is stopped after start-up rather than never started.
Leaving it running without the host's setup is not an option: a Caido with no
project selected answers every proxied request with a 500.

Only a run that went through ``strix.jitera.bootstrap`` has the variable, so
upstream Strix (and its tests) keep Caido.
"""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from collections.abc import Mapping

    from agents.sandbox.session import BaseSandboxSession


logger = logging.getLogger(__name__)

CAIDO_VAR = "STRIX_CAIDO"
DEFAULT_CAIDO = "false"

_OFF = frozenset({"", "0", "false", "no", "off"})

# The image's entrypoint waits for Caido before it writes the proxy settings.
# The gateway's worker lets that wait run to 300 s, so wait as long for it.
_ENTRYPOINT_WAIT_S = 300

_TAKE_OUT_SCRIPT = f"""
set -u
if command -v caido-cli >/dev/null 2>&1; then
  # The entrypoint starts Caido, writes the proxy settings, then execs the
  # keep-alive. Removing the settings before that would be undone.
  waited=0
  until pgrep -fx 'tail -f /dev/null' >/dev/null 2>&1; do
    [ "$waited" -ge {_ENTRYPOINT_WAIT_S} ] && break
    sleep 1
    waited=$((waited + 1))
  done
fi
sudo -n rm -f /etc/profile.d/proxy.sh
for f in /etc/environment /etc/wgetrc; do
  [ -f "$f" ] && sudo -n sed -i '/proxy/Id' "$f"
done
for rc in "$HOME/.bashrc" "$HOME/.zshrc"; do
  [ -f "$rc" ] && sed -i '/profile\\.d\\/proxy\\.sh/d' "$rc"
done
pkill -f '[c]aido-cli --listen' || true
if env -i HOME="$HOME" PATH="$PATH" sh -lc env | grep -qi 'proxy='; then
  echo "a login shell still gets proxy settings" >&2
  exit 1
fi
tries=0
while pgrep -f '[c]aido-cli --listen' >/dev/null 2>&1; do
  tries=$((tries + 1))
  if [ "$tries" -ge 10 ]; then
    echo "caido-cli is still running" >&2
    exit 1
  fi
  sleep 1
done
echo caido-off
"""


def enabled(env: Mapping[str, str] | None = None) -> bool:
    """Whether this run uses Caido. True when the variable is unset (upstream Strix)."""
    value = (os.environ if env is None else env).get(CAIDO_VAR)
    if value is None:
        return True
    return value.strip().lower() not in _OFF


async def take_out_of_sandbox(session: BaseSandboxSession) -> None:
    """Remove the image's proxy settings and stop caido-cli inside the sandbox.

    Raises when the proxy settings could not be removed: the agent's traffic
    would then reach a Caido nobody set up and fail.
    """
    result = await session.exec(_TAKE_OUT_SCRIPT, timeout=_ENTRYPOINT_WAIT_S + 60)
    if not result.ok():
        detail = result.stderr.decode("utf-8", errors="replace").strip()[:500]
        msg = (
            f"Could not take Caido out of the sandbox (exit {result.exit_code}): {detail}. "
            "Set JITERA_PENTEST_CAIDO=true to run with Caido instead."
        )
        raise RuntimeError(msg)
    logger.info("Caido is off: the sandbox's traffic goes straight to the target")

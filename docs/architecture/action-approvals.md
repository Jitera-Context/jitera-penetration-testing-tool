# Action approvals: a person confirms risky actions

For a target that must not be harmed, such as production. When it's on, a scan
stops before an action that could cause real damage and waits for a person to
approve or decline it. Other agents keep working meanwhile.

## Turn it on

```bash
JITERA_PENTEST_ACTION_APPROVALS=true
```

| Setting (`JITERA_PENTEST_…`) | Default | What it does |
|---|---|---|
| `ACTION_APPROVALS` | `false` | Turns the check on |
| `ACTION_APPROVAL_MODE` | `ask` | `ask` waits for a person; `auto` blocks risky actions without asking |
| `ACTION_APPROVAL_TIMEOUT_SECONDS` | `300` | How long to wait for an answer |
| `ACTION_APPROVAL_ON_TIMEOUT` | `block` | Without an answer: `block` or `allow` |
| `ACTION_APPROVAL_MODEL` | the scan's model | The model that judges each action |
| `ACTION_APPROVAL_DIR` | unset | Headless scans: the folder where the answers arrive |

**Where the person answers:** the terminal UI, the live viewer, or, in a
headless scan (`-n`), whatever program watches `ACTION_APPROVAL_DIR`. A headless
scan in `ask` mode with no folder has nobody to ask: each risky action waits out
the timeout. Use `auto` there.

## What is checked

The check (`strix/core/action_approvals.py`, from upstream) runs before
`exec_command`, `write_stdin`, `repeat_request`, `call_mcp` and `apply_patch`.
A model rates the action; one that would delete or change someone's real data,
change the target, or disrupt a service waits. An action the model could not
judge is blocked.

It is a safety net, **not a guarantee**: a model decides what is risky and can
miss something, a script fetched at run time is judged by its visible command,
and other tools (web search, and our own read-only probes) are not checked. It
adds one or two model calls to every checked action, so a scan is slower and
costs more. Keep the target's scope, test accounts and backups in order as well.

## The headless contract

`strix/jitera/approval_files.py`. One folder per scan, writable only by its
owner, outside any scanned source folder (the scan refuses to start otherwise).
Every file is JSON with `"schema": "jitera-action-approval.v1"` and the `id`,
and the scan writes each one whole (temporary file, then rename). The
controller must do the same.

| File | Written by | Fields |
|---|---|---|
| `<id>.request.json` | the scan | `agent_id`, `agent_name`, `tool`, `summary` (the whole action, any length, several lines), `category`, `reason`, `truncated`, `created_at`, `expires_at` |
| `<id>.decision.json` | the controller | `decision`: `approve` or `decline`; `decided_by` (optional) |
| `<id>.result.json` | the scan | `decision`: `approved`, `denied`, `timed_out` or `blocked` (the scan stopped); `decided_by` |

- A request with no result is open. Each request gets exactly one result.
- An invalid decision file is ignored, so the timeout still applies.
- `truncated: true` means the scan could not show all of it. It can only be
  declined; approving it declines it.
- `summary` is not masked. It can hold tokens and personal data, so mask it
  before showing it.

## Jitera Gateway integration (proposed, not built)

Researched on 2026-12-28 at gateway commit `e3ef6bb3e8`.

**Today** the gateway's "This is a production environment" option holds each
*engine start*, hint, retry and follow-up run until the test's owner approves it
in the chat. Once an engine is approved, nothing it does asks again. The
gateway's own decision log (`docs/secharness/plans/engine-interface.md`,
2026-11-03) lists approval inside a run as not done because "neither engine can
pause". Since fork commit `e2d648b2`, which the gateway already pins, ours can.

**Proposal:** reuse that flow with one new kind of step, `engine_action`.

```mermaid
sequenceDiagram
    participant E as Jitera engine (-n)
    participant F as native/approvals/
    participant A as Sandbox chat app (approval.mjs)
    participant C as AI Controller API
    participant P as Test owner (dashboard)
    E->>F: id.request.json
    A->>F: watcher reads it
    A->>C: approval event, kind engine_action
    C->>P: card: agent, action, reason
    P->>C: POST …/app/approval (owner only, audited)
    C->>A: POST /api/approval
    A->>F: id.decision.json
    F->>E: action runs, or is blocked with the reason
    E->>F: id.result.json (closes the card)
```

| Part | Change |
|---|---|
| `internal/secharness/oss/types.go`, `harness/harness.go` | `RunSpec` carries whether the test is production, as it carries `Parallel` |
| `oss/engines/strix/strix.go` `Start` | For a production run of the Jitera engine, set `STRIX_ACTION_APPROVALS=true`, `STRIX_ACTION_APPROVAL_DIR=<RunRoot>/native/approvals` and a long `STRIX_ACTION_APPROVAL_TIMEOUT_SECONDS`. Leave `ON_TIMEOUT` on `block` |
| `deploy/secharness/agent/state/approval.mjs` | Add `engine_action`; the watcher also reads the running engine's requests and results; a decision writes `<id>.decision.json`. A new status, `expired`, closes a card nobody answered |
| `agent/engines/approved.mjs` | `carryOut` does nothing more for `engine_action`: the engine reads the decision itself |
| `internal/api/penetration_app.go` | Add the kind and status to `harnessApprovalKinds` / `harnessApprovalStatus`, and the fields below. Owner check, audit events and secret masking already apply |
| `web/src/lib/secharness-chat.ts`, `secharness-app.tsx` (`ApprovalCard`) | Add the step and show the action as a multi-line code block with agent, tool and reason |
| `web/src/i18n/en.json`, `ja.json`; help page; new-test form | Words for the card; say that risky actions ask too |
| `native/hooks/install.py`, `engines/jitera/jitera.go`, `factory/sources.json` | Pin the fork commit that has the folder. The five pinned files don't change |

**Limits to change on the way**

- A step's text is one line of at most 512 bytes (`APPROVAL_TEXT_BYTES`,
  `harnessApprovalText`). Commands and request bodies are longer, and a person
  must not approve what they can't see. Give `engine_action` its own multi-line
  field with a larger bound; past the bound, or where masking hides part of the
  action, offer Decline only.
- A test asks at most 200 steps (`MAX_STEPS`). Risky actions need their own
  budget, so that they can't use up the engine starts.
- The dashboard ignores a kind it doesn't know, and the API rejects the whole
  chat state. Ship the API and dashboard before the template.
- A test with no activity for 24 hours is stopped, so keep the engine's timeout
  below that.

**To decide**

1. Does the production option always turn this on, or is it a separate checkbox?
   Suggested: always on, since it is what "production" promises.
2. Keep the approval of each engine start as well? Suggested: yes at first.
3. Browser writes through the sandbox's MCP server already ask the person
   (`machine/person/send.go`), and `call_mcp` is also checked here, so one
   action could ask twice. Suggested: let the MCP server's question stand and
   skip the engine's check for that server.
4. Strix, Cairn and Decepticon have no such bridge. The card must not promise
   it for them.

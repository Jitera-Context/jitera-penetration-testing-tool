---
name: asset-map
description: Work from the scan's asset list -- the OpenAPI file of every API, screen and webhook receiver of the target, built from its code before the scan -- instead of mapping the code, and seed the threat model from its README and security schemes
template: jinja
---

# Working from the asset list

This scan was given an asset list before it started: an OpenAPI 3.1 file
(`openapi.yaml`) of every HTTP entry point of the target -- its APIs, screens
and inbound webhook receivers -- with a `README.md` beside it and, when the
target has websockets, an AsyncAPI 3.0 file (`asyncapi.yaml`) of its channels.
They were made from the code of the target's repositories, so the mapping
phase is done: never map the repository and never re-enumerate what the list
holds. Your instructions say where the files are in your workspace (as an API
specification, or in a RESOURCES list).

## Reading it

- `README.md` first: the apps and their hosts, sign-in and roles, the entry
  points to start with, and what the list could not cover.
- In `openapi.yaml` each operation is one entry point. Its `operationId` is its
  name everywhere in this test; `tags` name its app and kind (`api`, `screen`,
  `webhook`); `security` names the schemes that guard it (`security: []`: no
  sign-in); `x-wstg` names the WSTG 4.2 tests to run on it, `x-cwe` weaknesses
  to check for, `x-data` what is at stake, and a screen's `x-calls` the APIs it
  calls. A path parameter's description says when an id crosses a team,
  tenant or user boundary.
- An operation tagged `unreviewed` is as a static route scan found it in the
  code: confirm it answers before you rely on it.

## Seed the threat model from it

The root agent does this before it spawns testers: call `get_threat_model` on
the target and, when no model exists yet, write one with `save_threat_model`
from the list rather than from a fresh look at the code.

- **Sign-in and roles**: every entry of `components.securitySchemes` (its type,
  where the credential travels, its description) and the README's sign-in
  section. Name each role and how a tester gets a credential for it.
- **Tenants**: the boundaries the parameter descriptions name (team, tenant,
  organization, user) and the operations whose ids cross them -- the
  object-level authorization candidates (WSTG-ATHZ-04).
- **Attack surface**: the hosts, the operations with no sign-in, the webhook
  receivers, the operations that change data, and the README's entry points to
  start with.
- Say which statements the list makes (observed in code) and which you infer.

## Testing from it

- Split the work by tag or by operationIds, one tester per part, and name the
  part's operations by operationId in each task.
- On each operation, run the WSTG tests its `x-wstg` lists and any others that
  apply. Confirm every issue with a request against the live target.
- Read code only for the operation under test: its handler, its access checks,
  and the input that reaches SQL, the shell, files or outbound requests. Never
  read the repository file by file.
{% if coverage_tools %}
- Record coverage with the operationId as the surface and the WSTG test id as
  the risk area (`record_coverage(surface="getApiKeys", risk_area="WSTG-ATHZ-04",
  ...)`). Anything you reach that the list does not hold keeps its own method
  and path. A check of the code alone (the secrets and dependency passes, a
  finding in a file) is recorded with its repository file as the surface
  (`shop-api/config/secrets.yml`).
{% endif %}

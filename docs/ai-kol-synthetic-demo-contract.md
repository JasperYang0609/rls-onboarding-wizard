# AI KOL synthetic access demo contract

## Scope

Create an isolated, synthetic OpenClaw read-access demonstration. The demo must
show one allowed company-shared request, one denied cross-department sensitive
request, and one denied display-name/role claim.

## Non-goals

- No production deployment or merge.
- No database RLS, Discord role, Notion, Drive, or customer permission changes.
- No real salary, customer, credential, or client data.
- No claim that this demo changes source-platform authorization.

## Acceptance

- A deterministic gate resolves the verified Discord numeric ID.
- The gate returns a resource path only after `ALLOW`.
- Denials do not expose a resource path or sensitive content.
- Source permission denial always overrides an OpenClaw-side allow.
- Focused tests cover unknown identity, cross-department sensitive access,
  out-of-scope fields, path traversal, scoped grants, and expired grants.
- Allowed and denied answers remain natural and do not repeat a synthetic-data
  disclaimer inside the dialogue. The activation message and published image
  caption disclose that the isolated demo uses synthetic data.

## Rollback

Delete the local demo branch and isolated demo clone. No live state is changed.

## Stop conditions

Stop before any production permission mutation, public release, customer data
use, account login, or attempt to bypass an authoritative source denial.

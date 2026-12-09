# Security policy

## Reporting a vulnerability

Please report privately. Do not open a public issue for a vulnerability.

Use GitHub's private reporting: on the repository page open **Security**, then **Report a vulnerability**.
Include what you found, how to reproduce it, and the version or commit. Do not include real financial
data; use invented figures. You can expect an answer within about a week; this is a hobby project
maintained by one person, so there is no fixed timeline for fixes.

## Supported versions

There are no tagged releases yet. Only the current head of the default branch is supported. Run
the latest commit and apply updates when you pull.

## Scope

FinPilot is a self-hosted app. In scope: authentication and sessions, the agent API and its keys,
data isolation between users, the statement and file importers (malformed or hostile files), the
SSRF guard for user-supplied URLs, secrets handling, and the container and compose configuration.

Out of scope: a host or network you operate badly (publishing ports on `0.0.0.0`, no TLS, a leaked
`.env` or backup key), vulnerabilities in third-party services or in dependencies without a way to
exploit them through FinPilot, denial of service by an authenticated user on their own instance,
and findings that need a malicious administrator of the instance.

Hardening guidance for operators is in the README (reverse proxy, backups, `check-config`).

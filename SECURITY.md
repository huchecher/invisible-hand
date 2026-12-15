# Security Policy

## Trust Architecture

**Invisible Hand** operates with local macOS Accessibility, Screen Recording, and Apple Events privileges. Security and user sovereignty are first-class architectural invariants:

1. **Loopback-Only Authenticated Bus (`127.0.0.1:17880`)**
   - `handsd` binds strictly to `127.0.0.1` and enforces `Host` & `Origin` checks (CSRF protection) plus a per-user `0600` secret token (`~/.invisible-hand/daemon.token`) and `HttpOnly; SameSite=Strict` cookies.
2. **Hardcoded L1 / L2 / L3 Safety Gate**
   - **L1 (Auto)**: Read-only snapshots, background `AXPress`, value writes, 35ms micro-hover.
   - **L2 (Shielded)**: Physical cursor clicks, drag-and-drop, external navigation.
   - **L3 (Human Approval Required)**: Payments, deletion, publishing, sending external messages, or cross-app secret exfiltration. Approvals expire automatically in 10 minutes and use single-use tokens.
   - **Global Panic Lock**: One click in the Phantom HUD or `ihand panic --lock` immediately freezes all non-dry-run actions.
3. **Prompt Injection & Cross-App Exfiltration Immunity**
   - Untrusted web content is sanitized before returning to LLMs; secrets/tokens observed in one app are taint-tracked and blocked from being pasted into outbound apps.
4. **Reversible by Default (APFS TimeMachine)**
   - File/directory modifications can be checkpointed with zero-copy APFS clones and rolled back atomically via `renamex_np(..., RENAME_SWAP)`.

## Intended Use & Disclaimer

Invisible Hand is designed strictly for **authorized personal automation and local agent orchestration on your own macOS device**. Do not use it to bypass security controls, CAPTCHAs, or terms of service.

## Reporting a Vulnerability

If you discover a security vulnerability (e.g., auth bypass, CSRF, prompt-injection escape, or privilege escalation), please **do not** open a public issue. Instead, report it privately via GitHub Security Advisories on this repository with reproduction steps and impact assessment.

# Project Progress

Last updated: 2026-05-07 Asia/Shanghai

## Workspace

- Root: `/home/ubuntu/hy127v5.11_RemoteDesktopTool`
- Current state: this directory is not a Git repository; no `.git` exists under this workspace.
- Existing files:
  - `方案设计/rustdesk-self-host-plan.md`
  - `方案设计/rustdesk-lite-plan.md`
  - `.claude/settings.local.json`

## Conversation Summary

The work focused on RustDesk self-hosting plans for personal remote desktop use.

1. Reviewed the original RustDesk self-host plan for logic, rigor, feasibility, and stability.
2. Updated `方案设计/rustdesk-self-host-plan.md` based on the review:
   - Added capacity planning based on concurrent relay sessions and bitrate.
   - Changed Docker examples from `latest` to fixed `rustdesk/rustdesk-server:1.1.15`.
   - Clarified that Key is the server public key, not an access-control mechanism.
   - Added SSH/UFW ordering to avoid locking out the server.
   - Added private key backup, upgrade, rollback, and recovery notes.
   - Clarified P2P, IPv6, relay, and bandwidth assumptions.
3. Discussed why Docker is not mandatory.
4. Established that for personal use, the lighter default should be RustDesk Server binary plus systemd.
5. Reviewed `方案设计/rustdesk-lite-plan.md` rigorously without editing it yet.
6. Attempted Git commit and GitHub push, but the workspace is not a Git repository. User needs to provide a target GitHub remote or initialize policy.

## Verified Facts

- RustDesk Server OSS currently uses `hbbs` for ID/rendezvous and `hbbr` for relay.
- Basic OSS ports:
  - TCP `21115-21117`
  - UDP `21116`
- Web Client ports `21118-21119` are optional and not needed for the personal lightweight plan.
- Pro API/Web Console port `21114` is not needed for OSS-only personal use.
- GitHub latest release was checked during the conversation and was `1.1.15`, published 2026-01-12.
- `rustdesk-server-linux-amd64.zip` exists in the `1.1.15` release.
- Docker Hub tag `rustdesk/rustdesk-server:1.1.15` exists.
- Official RustDesk install docs describe relay traffic for 1920x1080 as roughly `30 K/s` to `3 M/s`, with office use around `100 K/s`.

## Current Review Findings For `rustdesk-lite-plan.md`

The lightweight plan is mostly correct and suitable for personal use, but should be tightened before final use:

1. Backup command risk:
   - Current `sudo cp /var/lib/rustdesk/id_ed25519 ~/rustdesk-key-backup.pem` may create a root-owned file in the user's home.
   - Prefer `sudo install -m 600 -o "$USER" -g "$USER" ...`.
2. Upgrade and rollback should stop services before replacing binaries:
   - Use `systemctl stop hbbs hbbr`, replace binaries, then `systemctl start hbbs hbbr`.
3. systemd service generation uses `<服务器公网IP>` placeholder inside a heredoc:
   - Risk: user copies it without replacing the placeholder.
   - Prefer a `SERVER_HOST="..."` variable or a stronger manual replacement warning.
4. Bandwidth section mixes cloud Mbps with official K/s/M/s:
   - Add explicit conversion and formula based on concurrent relay sessions.
5. Download commands assume amd64:
   - Add `uname -m` and mapping for `x86_64 -> amd64`, `aarch64 -> arm64v8`.
   - Add dependency install for `wget` and `unzip`.
6. Key boundary should be clearer:
   - Key is the server public key for trust/encryption, not device access control.
   - Actual control depends on controlled-side password, confirmation, permissions, and optional IP allowlist.

## Recommended Next Steps

1. Apply the above review findings directly to `方案设计/rustdesk-lite-plan.md`.
2. Decide whether `rustdesk-lite-plan.md` should be the main recommended plan and Docker should remain optional.
3. If GitHub push is still needed:
   - Either provide a GitHub remote URL for this directory.
   - Or move/copy these docs into an existing Git repository.
   - Then commit and push.

## Suggested Commit Message

```text
docs: refine RustDesk self-hosting plans
```

## Important Paths

- Main detailed plan: `方案设计/rustdesk-self-host-plan.md`
- Lightweight personal plan: `方案设计/rustdesk-lite-plan.md`
- This progress file: `PROJECT_PROGRESS.md`

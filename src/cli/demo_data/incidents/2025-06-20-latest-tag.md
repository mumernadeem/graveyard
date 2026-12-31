# Incident: The rollback brought back the broken version
# Date: 2025-06-20
# Severity: P2
# Service: checkout

This is an example. It did not happen.

## What happened

A release had a bug. We went back to the old deployment file, but the bug stayed
for another 40 minutes.

## Root cause

Both files said `checkout:latest`, and that name already pointed to the broken
version. The old file started the new image.

## Deploy rules

A fixed version in the file would have made the rollback work.

```graveyard
- type: image_tag
  block_latest: true
```

# openmlr migration

## What was copied

The snapshot contains 381 project files before this guide including `.github/`, `assets/`, `backend/`, `data/`, `frontend/`, `scripts/`, `site/`. The source revision was `c77ae5ab57b7`. Selected local edits are included. The source checkout was retained. Nested repositories have their own guides.

## How it was copied

A filtered file snapshot was packaged in a tar archive for removable storage and transferred over SSH to an isolated Linux x86-64 directory. SHA-256 checks cover the extracted files. The transfer excludes Git internals, installed dependencies, virtual environments, local credentials, caches and build products. Preserve the relative paths and executable bits when extracting.

## Restore on Linux

1. Use Node.js matching the project manifest and run `pnpm install --frozen-lockfile --ignore-scripts`.
2. Run `uv sync --project backend` and use `pnpm --dir frontend build`. Supply fresh provider credentials. Local workspaces, database state and generated dependency exports stayed behind.
3. Populate a private .env from .env.example with development values. Keep it out of Git.

# Contributing & Release Workflow

TestPilot changes frequently, so `main` is kept releasable and every iteration follows a short-lived branch + tagged release.

## Branching

- `main`: always deployable and verified; no direct feature work on `main`.
- `fix/<topic>` or `feat/<topic>`: one focused iteration branched from `main` (for example `fix/v0.3.1-quality-reliability`).
- Keep branches short-lived and commit in small logical units (`fix(validation): ...`, `feat(targets): ...`, `docs: ...`).
- When verification passes, merge the branch into `main` with `--no-ff` so the iteration boundary is visible in history, then delete the remote branch if no longer needed.
- A long-lived `develop` branch is intentionally not required for the current single-maintainer cadence; introduce it only when parallel feature work needs an integration buffer.

## Release Checklist

1. Run the full automated suite: `python -m pytest -q`.
2. Run a real end-to-end task against Mock Shop normal mode (`:8001`) and Bug mode (`:8002`), plus at least one independent target/model path when the change touches targets, models or the workflow.
3. For quality-gate or prompt changes use the cloud/OpenAI-compatible model path for verification so small local-model limitations do not mask design defects; local Ollama remains the default product runtime.
4. Confirm `README.md` contains no machine-specific absolute paths or secrets.
5. Update `CHANGELOG.md`, bump `APP_VERSION` defaults in `backend/config.py` and `.env.example`, and merge to `main`.
6. Tag the merge commit (`vX.Y.Z`) and push `main` plus the tag:
   `git push origin main --follow-tags`.

## Release Notes Convention

- `v0.3.x`: quality/reliability of the existing closed loop.
- `v0.4.x`: new capabilities (additional adapters, orchestration features, model integrations).
- Breaking API or storage changes require a migration note in `CHANGELOG.md`.
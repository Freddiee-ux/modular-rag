# Modular RAG

Modular RAG runs for one application per deployment. A deployment may manage multiple datasets. Use the same Python pipeline for every dataset, with local files and PostgreSQL + pgvector. JOSS is test data only. Prioritize simplicity, reproducibility, traceability, and measurable quality.

## Working Rules

- Read PRD.md, Functional-Requirements.md, IMPLEMENTATION-PLAN.md, and relevant source code before making changes.
- Follow the approved requirements and implementation plan. Inspect the current implementation; do not assume that planned features already exist.
- Work only within the requested scope. Do not implement future milestones or unrelated features without approval.
- If requirements conflict or an architectural decision is unclear, explain the issue and ask for clarification.

## Engineering Principles

- Keep the architecture a modular monolith with clear responsibilities and independently testable components.
- Use one document parsing tool through parse_document() for all supported formats. The tool is undecided. Do not add a parsing dependency until it is approved. Never select processing by application name, dataset ID, folder convention or test corpus. Do not add per-dataset adapters, tables, functions or required metadata. Use plain domain names from PRD section 1. Keep test-only analysis outside src/rag/.
- Prefer simple solutions and existing dependencies. Avoid unnecessary abstractions, frameworks, and infrastructure.
- Use explicit data contracts, type hints, configuration-driven behavior, and clear error handling.
- Preserve data lineage, version history, dataset isolation, and reproducibility across pipeline stages.
- Introduce new dependencies or architectural changes only when justified and approved.
- Never expose credentials or private dataset content in code, logs, tests, or external services without permission.

## Development and Testing

- Inspect existing code and tests before editing. Preserve changes made by the user or other agents.
- Make small, focused changes and add or update tests for changed behavior.
- Follow the repository's conventions and manage Python dependencies with uv.
- Use synthetic fixtures for unit tests and isolated databases for integration tests.
- Run relevant checks before reporting completion:

  ```sh
  uv run pytest -m "not integration"
  uv run ruff check .
  uv run ruff format --check .
  ```

- Run integration tests when applicable. Report failed, skipped, or unavailable checks honestly.
- Update documentation when behavior or interfaces change.

## Agent Collaboration

- The planning agent defines scope, interfaces, acceptance criteria, and task dependencies.
- Implementation agents follow assigned tasks and file ownership without expanding scope.
- Delegate independent tasks in parallel only when supported by the environment. Avoid concurrent edits to shared files.
- The lead agent reviews changes and verifies the integrated result.
- Do not commit, push, or merge changes without authorization.

## Definition of Done

A task is complete when its acceptance criteria are met, relevant tests and checks have been run, documentation is consistent, and any remaining limitations are reported.

Report the changes made, verification results, and unresolved issues. Never claim implementation or benchmark success without evidence.

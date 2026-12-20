# Perpetual Investment Research AI Agent

Course project for MLOps: a long-running AI workflow that prepares source-grounded research cards for Russian public companies.

## Current scope

The first version receives an annual report and IFRS statements for one company, extracts evidence, prepares a draft card, waits for a human decision, and records the approved version. The user remains responsible for any investment decision.

Temporal is selected as the workflow engine. The architecture is being recorded; implementation, recovery, observability, and load experiments follow in the `BUILD-*` tasks.

## Repository map

- `ПАСПОРТ ПРОЕКТА.md` — product purpose, scope, and decisions.
- `ПРОДУКТОВАЯ ПРОРАБОТКА.md` — user scenario and card contract.
- `ОБЗОР, РЕТРОСПЕКТИВА И ПЛАНИРОВАНИЕ.md` — sprint history and plan.
- [GitHub Project](https://github.com/users/MatveiKondratiev/projects/2/views/1) — live board with movable issues.
- `БЭКЛОГ.md` — board rule and transition criterion.
- `ТЕХНИЧЕСКОЕ ПРОЕКТИРОВАНИЕ.md` — state model, durable workflow guarantees, API, and test plan.
- `РЕШЕНИЕ ПО ОРКЕСТРАТОРУ.md` — the recommendation for the workflow engine.
- `РЕЕСТР РЕШЕНИЙ.md` — accepted decisions, recommendations, and open questions.
- `ПЛАН РЕАЛИЗАЦИИ.md` — implementation sequence after the orchestrator is approved.
- `КАРТА СООТВЕТСТВИЯ ЗАДАНИЮ.md` — requirement-to-experiment traceability for the course rubric.
- `СПЕЦИФИКАЦИЯ ЭКСПЕРИМЕНТОВ.md` — reproducible recovery and fairness/load experiment plan.

Local source documents and personal investment data are excluded from Git.

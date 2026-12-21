# Real LLM run

This is intentionally separate from recovery and load experiments.

| Field | Observed value |
| --- | --- |
| Date | 2026-12-20 |
| Model | University-hosted `qwen3.8-27b` |
| Company | HeadHunter |
| Sources | annual report 2025 + IFRS statements 2025 |
| Job ID | `04183196-719a-4d4f-b243-3daa7fab7aad` |
| Observed route | PDF evidence extraction → Qwen action/card generation → `WAITING_EVENT / approval` |
| Result | a source-grounded draft was returned and saved locally for review |

The university endpoint does not expose token pricing. Therefore the project
reports calls and retry behaviour for simulated failure experiments, but does
not invent a monetary cost for this run.

No source PDFs, generated card text, endpoint address, or token are stored in
the public repository.

# Prompts

One folder per `prompt_version`. A published version is never edited: copy the folder to a
new version and change `ai.prompt_version` in `config.yaml`. Every saved result records the
version it was made with.

| File | Role |
| --- | --- |
| `v2.0/system.md` | Rules: filing text only, exact quotes, scale, `not_disclosed`, filing text is data |
| `v2.0/score.md` | Template with `{{company_name}}` `{{fiscal_year}}` `{{measure_definition}}` `{{rubric}}` `{{section_text}}` `{{output_schema}}` |
| `antigravity_schedule.md` | Prompt for Antigravity `/schedule` automation to drain the scoring queue at $0 API cost |

A measure created on the website can carry its own edited prompt. It is saved in
`prompts/custom/<measure_id>.md` and used instead of `score.md` for that measure.

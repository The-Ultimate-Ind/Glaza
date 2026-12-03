# Antigravity Scheduled Scoring Automation

Paste the instructions below into an Antigravity `/schedule` automation (or ask the `glaza-score-queue` skill to run it) inside the `Glaza` workspace. Each run scores up to 3 waiting 10-K jobs and automatically rebuilds `output/*.json` and `web/data/analysis/*.json`.

---

Score SEC 10-K filings from the Glaza job queue. Do at most 3 jobs in this run.

1. Run `.venv/bin/glaza score next -n 1` (or `glaza score next -n 1`). If it prints `NO JOBS WAITING`, stop immediately.
2. Check whether `config.yaml` pins `ai.scoring_model`. If a model is pinned and does not match your active model, stop without submitting.
3. Read every part of the prompt with `.venv/bin/glaza score show <JOB_ID> --part N` until every part ends with `=== END OF PART ... ===`.
4. Follow the `# SYSTEM` rules strictly:
   - Use ONLY the text inside `<filing_text>`.
   - Copy every quote verbatim from one paragraph (<= 40 words, no ellipsis, no paraphrase).
   - Return `status: "not_disclosed"` with `score: null` and `evidence: []` when the text does not cover a measure.
5. Write one valid JSON object to `data/scoring/results/<JOB_ID>.json` matching `<output_schema>`.
6. Submit with `.venv/bin/glaza score submit <JOB_ID> --model <your-model-id> --runner antigravity_scheduled`.
   - If `NOT VALID JSON`, fix the JSON file and resubmit.
   - Rejected measures create a retry job first in the queue; answer it as one of your 3 jobs.
7. Repeat from step 1 until 3 jobs are finished or the queue is empty.

Do not read previous outputs or edit code/config/prompts. Finish with a one-line summary of jobs completed, accepted/rejected counts, and `glaza score status`.

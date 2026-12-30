# Implementation plan

The application finds jobs, ranks them, tailors a truthful resume, fills the parts of a form it is
sure about, and then stops. The candidate reviews and submits.

## Order of work

Each step is tested before the next one depends on it.

| Step | Modules | Done when |
| --- | --- | --- |
| 1. Foundations | `models`, `config`, `tracker`, `security` | bad config is rejected; history survives re-runs; secrets are caught |
| 2. Discovery | `sources/*`, `http`, `normalize`, `discovery` | each adapter parses its documented response shape; duplicates merge |
| 3. Judgement | `analysis`, `matching`, `scam` | hard blockers are separate from the score; every result has a reason |
| 4. Resume | `resume/*`, `facts`, `llm` | page limit, extractable text, no fact that is not in the profile |
| 5. Applications | `browser/*` | fills safe fields, leaves sensitive ones, never submits |
| 6. Daily use | `dashboard`, `outreach`, `scheduler`, `notify`, `cli` | numbers equal the tracker's records |
| 7. Whole system | demo, integration tests, docs | the demo runs offline end to end |

## Decisions

- **No button is ever clicked by the browser assistant**, including "Next". You move between steps and it
  fills what appears. That makes "never submits" easy to check in the code.
- **Rules first, AI optional.** Everything works with no AI service. If you turn one on, its wording is
  discarded whenever it contains a number or technology that is not in your profile.
- **Private data lives in one folder**, `private/`, which Git ignores.
- **Local only.** The dashboard is a file on your computer, not a website.

## Structure

See [ARCHITECTURE.md](ARCHITECTURE.md).

# Architecture

```mermaid
flowchart TD
  S[Public job sources] --> D[Discovery<br>sources, http, discovery]
  D --> N[Clean up and remove duplicates<br>normalize, tracker]
  N --> A[Read requirements<br>analysis, skills]
  P[(private/profile.yaml)] --> M
  A --> M[Eligibility and score<br>matching]
  A --> C[Scam check<br>scam]
  M --> T[(Tracker<br>private/jobs.db)]
  C --> T
  T --> R[Tailored resume<br>resume, facts, optional llm]
  P --> R
  R --> B[Form assistant<br>browser]
  B --> H{{You review and submit}}
  H -->|you confirm| T
  T --> W[Dashboard, CSV, notifications, outreach drafts]
  K[Scheduler] --> D
```

| Module | Job |
| --- | --- |
| `config`, `models` | Validate every file and record. Unknown keys and bad values are errors that never repeat private values. |
| `http` | Retries, a pause between calls to one host, a size limit, robots.txt for ordinary pages, and a blocklist that covers redirects. |
| `sources/adapters` | One short function per source. Add one by writing a function and decorating it with `@adapter("name")`. |
| `normalize` | Text, addresses, dates, pay, places, and the rules for when two postings are the same job. |
| `analysis`, `skills` | Split a description into required and preferred, and keep the sentence that proves each hard requirement. |
| `matching` | `eligibility` finds stated blockers. `match` scores. Neither changes the other. |
| `scam` | Weighted rules, each with an explanation. |
| `tracker` | SQLite. The history table refuses edits and deletions. |
| `resume/build`, `resume/pdf` | Choose facts, fit the page, compile without shell access, then read the PDF back and check it before saving. |
| `facts` | Rejects numbers and technologies that are not in the profile. |
| `browser/fieldmap` | Pure rules: fill, sensitive, or unclear. |
| `browser/assistant` | Opens, verifies, fills, marks. |
| `dashboard`, `notify`, `outreach`, `scheduler`, `security`, `cli` | Daily use. |

## Rules worth knowing before you change something

- Only `DISCOVERED`, `SHORTLISTED`, `INELIGIBLE` and `SUSPICIOUS` change on their own. Once you act on a job, a new
  discovery run refreshes its details but not its status.
- Two different requisition numbers from one company are two jobs, even with the same title.
- Totals on the dashboard count jobs that ever reached a status, so an interview still counts as an application.
- Eligibility is checked twice: on discovery, and again on the live page before anything is filled.

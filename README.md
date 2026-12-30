# Job application assistant

Finds jobs from public career sources, ranks them against your real experience, tailors a page-and-a-half
resume for each, fills the parts of the application it is sure about, and keeps track of everything.

**You review and submit every application yourself.** The program has no code that can press Submit.

## What it does

| | |
| --- | --- |
| Finds jobs | Greenhouse, Lever, Ashby, Workday, SmartRecruiters, Amazon Jobs, RemoteOK, Remotive, Arbeitnow, and company pages that publish standard job data. Not LinkedIn, which doesn't allow it. |
| Ranks them | A score out of 100 with its reasons, what you're missing, and the sentence that rules a job out if one does. It is this tool's estimate, not an employer's score. |
| Checks for scams | Fees, check deposits, gift cards, chat-only interviews, hidden links and more, each with the words that raised it. |
| Tailors resumes | Picks your most relevant true achievements, and makes a LaTeX file and a PDF. It never adds a skill you don't have to raise the match. |
| Prepares applications | Opens a visible browser, fills certain fields, uploads the resume, and marks the rest for you. |
| Tracks | Every status change with its time, resume versions, follow-ups, waiting periods between applications to one company, and a dashboard. |

## Set up

You need Python 3.11 or newer, and LaTeX for the PDFs.

```bash
git clone https://github.com/Rakshith7890/job_automation
cd job_automation
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
playwright install chromium
git config core.hooksPath .githooks   # checks for secrets before each commit
```

LaTeX: [MiKTeX](https://miktex.org) on Windows, `brew install --cask mactex-no-gui` on macOS, or
`sudo apt install texlive-latex-extra texlive-fonts-recommended lmodern` on Ubuntu.

Try it first on made-up data. This works offline:

```bash
python -m jobassist demo
```

Then open `demo_output/dashboard.html`.

## Use it with your own details

```bash
python -m jobassist init            # makes private/profile.yaml, which Git ignores
python -m jobassist check           # tells you what is missing
python -m jobassist check-sources   # tells you which job sources answer
```

Edit `private/profile.yaml`. Everything on your resumes comes from this file, so write only what is true.
To change roles, places, score weights or times, copy `config/settings.yaml` to `config/settings.local.yaml`.

## Every day

```bash
python -m jobassist discover        # look now; takes a few minutes, because it reads each site slowly
python -m jobassist list            # best first
python -m jobassist show 12         # why job 12 scored as it did
python -m jobassist resume 12       # make a tailored resume
python -m jobassist apply 12 15     # open and fill up to five applications
python -m jobassist status 12 "Interview scheduled" --note "Tuesday 2 pm"
python -m jobassist outreach 12 recruiter --name Sam   # writes a draft; never sends
python -m jobassist dashboard --open
```

Others: `rescore`, `follow-ups`, `export`, `scan`, `dashboard --public`. Add `--help` to any command.

### While `apply` is running

Green fields were filled. **Red** ones are sensitive (visa, demographics, legal, consent) and are always left
to you. **Amber** ones were unclear. Type `fill 12` after you move to a form's next step, and `submitted 12`
once you have submitted it. Only then is it marked Applied.

### Run it automatically

`python -m jobassist schedule` looks at 10:00 AM and 12:00 PM Eastern while its window is open. To run without
an open window, have your system start `python -m jobassist discover` in this folder: Task Scheduler on Windows,
or cron on macOS and Linux:

```
CRON_TZ=America/New_York
0 10,12 * * * cd /path/to/job_automation && .venv/bin/python -m jobassist discover
```

macOS cron ignores `CRON_TZ`, so write the times in your computer's own timezone there.

## AI is optional

Nothing here needs an AI service. If you want Claude to reword resume bullets, run `pip install anthropic`, put
`ANTHROPIC_API_KEY` in `.env`, and set both `llm.enabled` and `llm.allow_candidate_data` to true. It sends the
chosen bullets and the job's requirements, not your name, contact details or visa status. A rewording that changes a
number or adds a technology is thrown away. It can still shift the meaning in ways a program can't detect, so read it.

## What has and hasn't been tested

Tested automatically: every module, each source's documented format, the PDF checks, and a full application on a
local test form in a real browser, including a page that tries to submit itself.

Tried on live data: all the sources in `config/sources.yaml` were read on 30 December 2026, and the rules were
corrected against about 6,700 real postings. NVIDIA's Workday site answered some requests with "slow down". The program
then stops reading that site until the next run.

Not tested yet:

- **Live application forms.** Sites differ, and Workday in particular needs an account and many steps. Expect to fill more by hand there.
- **Desktop and email notifications**, and **AI rewording** against the real service.

## Limits

- Requirements are read by rules, so unusual wording can be missed. Read the posting before you apply.
- The skill list is in `jobassist/skills.py`. Add any that matter to you.
- The scam check finds common signs. A clean result is not a guarantee.

More: [architecture](docs/ARCHITECTURE.md), [security and privacy](docs/SECURITY.md), [plan](docs/PLAN.md).

## Tests

```bash
python -m pytest
```

Tests that need LaTeX or a browser are skipped if those aren't installed.

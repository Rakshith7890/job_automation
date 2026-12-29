# Security and privacy

## Where your data is

Everything about you is in `private/` on your computer: your profile, the tracker, resumes, drafts, the dashboard and
the separate browser profile. Git ignores that folder. There is no server and no account.

The files are not encrypted. Use your computer's disk encryption, and be careful with folders that sync to a cloud.

## What leaves your computer

| To | What | When |
| --- | --- | --- |
| Job sources | Search words such as "data engineer" | Discovery |
| An employer's form | Fields you can see being filled, and your resume | `apply`, only on a known hiring site or the company's own address |
| Your mail server | Job titles and companies | Only if you turn on email notifications |
| Anthropic | The chosen resume bullets and the job's requirements | Only if you turn on both `llm` switches |

Typing into a web form can send data to that site before you press Submit. Many hiring sites save drafts this way.

## What the form assistant will not do

- Press any button, including Next and Submit. It only clicks an entry in a drop-down list, ticks an answer you approved, and types.
- Fill in visa, citizenship, demographic, legal, consent, bank or password questions, even if you list an answer for them.
- Get past a robot check, a sign-in or a verification code. It stops and tells you.
- Fill a page on an address it doesn't recognise, or one with serious warning signs.

While it fills, the page is also stopped from submitting itself. A determined hostile site could still send what is typed.

## Untrusted text

Job descriptions come from strangers. They are shown as plain text in the dashboard, escaped in LaTeX (which runs without
shell access), protected against formulas in CSV files, and never placed in a command.

## Before you publish

Secrets go in `.env`, which Git ignores. `python -m jobassist scan` looks for keys, passwords, private files and your own
email and phone number in anything Git would publish. `git config core.hooksPath .githooks` runs it before each commit. It
finds common patterns, not every secret.

`dashboard --public` writes a page with job facts only: no scores, statuses, notes or resumes. The list itself can still
show what kind of work you're looking for.

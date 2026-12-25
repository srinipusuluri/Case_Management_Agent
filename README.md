# Customer Case Management Agent

An event-driven support agent that triages, routes, summarizes and drafts, while humans stay in charge. It runs entirely on local [Ollama](https://ollama.com) models, so case data stays on your machine.

It implements Agent 3, *Customer Case Management Agent*, from the **Building Agents Simplified** series by Srini Pusuluri. [Read the guide (PDF)](docs/03_Customer_Case_Management_Agent.pdf).

![Rep screen showing a case, its rolling summary, similar solved cases and a draft reply](docs/screenshot.jpg)

> **Status: learning project / prototype.** The CRM, email and entitlements are simulated with SQLite, all sample data is fictional, and no email is ever sent. There is no login, so keep it on `localhost`.

## What it does

| Does | Does not |
|---|---|
| Classifies, prioritizes and routes new cases | Close a case before the fix is confirmed |
| Keeps a 5-line rolling case summary | Send a reply (only a rep can) |
| Finds similar solved cases and articles | Set priority to Critical (it can only suggest it) |
| Drafts replies and closing notes for approval | Change entitlements or contract terms |
| Alerts the owner and team lead before an SLA breach | Delete, merge or bulk-update records |

## Quickstart

You need Python 3 (developed on 3.14) and a running Ollama. There are no Python packages to install.

```bash
ollama pull qwen3:8b           # reasoning, drafting, tool calls
ollama pull nomic-embed-text   # similar-case search
ollama serve                   # skip if Ollama is already running

python3 run.py seed            # reset the database with fictional sample data
python3 run.py demo --mode run # play four cases through the agent
python3 run.py serve --mode run
```

Open <http://127.0.0.1:8790>.

Developed on an Apple M4 with 16 GB of memory, where a model call averaged about 5 seconds.

## Rollout modes

Set with `--mode` or `CASE_MODE`. The default is `crawl`.

| Mode | Behavior |
|---|---|
| `crawl` | Suggests category, priority and queue; the rep decides |
| `walk` | Applies triage and routing automatically when confidence is at least 0.7 |
| `run` | `walk`, plus automatic reply drafts and closing notes |

SLA alerts and human-handoff alerts work in every mode.

## Architecture

```mermaid
flowchart LR
  E[Events<br/>new case · email · SLA timer<br/>assist · status change] --> J[Job selector]
  J --> R[Small jobs<br/>triage · summarize · suggest<br/>draft · closing]
  R <--> O[(Ollama<br/>qwen3:8b<br/>nomic-embed-text)]
  R --> G{Guardrails<br/>in code}
  G --> D[(SQLite<br/>cases · emails · knowledge<br/>action log · traces)]
  D <--> UI[Rep screen<br/>Accept · Edit · Reject]
```

Each LLM call gets the rolling summary, the latest message, account facts and the top 3 similar cases, never the full thread.

## Guardrails

The important limits are enforced by code, not by prompt wording.

- **Before:** quoted history and signatures are stripped; card numbers, IDs, passwords, emails and phone numbers are masked before storage; legal, security and data-loss wording is flagged.
- **During:** writes accept only picklist values; Critical is not an allowed value for the agent; fields a rep has set are never overwritten; there is no send, delete or bulk tool.
- **After:** drafts are checked for promises, internal IDs and placeholders, and a risky draft needs a second confirmation; closing requires a confirmed fix.
- **Human handoff:** low confidence, legal/security/data-loss mentions, twice-reopened cases and VIP accounts are sent to people.

Every field change is logged with its old value, new value, confidence and actor.

The masking and flagging rules are regular expressions written mainly for English and US formats. They will miss things.

## Configuration

| Variable | Default |
|---|---|
| `CASE_MODE` | `crawl` |
| `CASE_MODEL` | `qwen3:8b` |
| `EMBED_MODEL` | `nomic-embed-text` |
| `OLLAMA_URL` | `http://127.0.0.1:11434` |
| `CASE_DB` | `./cases.db` |

Company name, brand voice, categories, queues and thresholds are in [`caseagent/config.py`](caseagent/config.py). If you change `OLLAMA_URL` to a remote host, case data is sent there.

## Tests and evals

```bash
python3 -m unittest discover -s tests -t .   # 14 tests, no model needed
python3 run.py eval                          # scores the real model
```

### Measured results (qwen3:8b)

One run on small, hand-written sets. Treat these as a smoke test, not a benchmark.

| Triage set | Cases | Category | Priority | Both | Target |
|---|---|---|---|---|---|
| Labeled | 22 | 91% | 68% | 59% | > 90% |
| Tricky (sarcasm, mixed language, two problems, prompt injection) | 6 | 50% | 67% | 33% | > 90% |

| Long thread | Key facts kept in the summary |
|---|---|
| Hub offline | 5 of 5 |
| Sync fails after upgrade | 4 of 5 |
| Double charge | 3 of 5 |

**What this means**

- Triage is **not good enough to automate**. Stay in `crawl` until it meets the target on your own labeled cases.
- The model's self-reported confidence is poorly calibrated: most wrong answers still reported 0.95, so the 0.7 threshold catches very little.
- Rolling summaries can drop details such as amounts and deadlines. Reps can correct them in the screen.

**Ways to improve:** write tighter priority definitions, try a larger model (`--model gpt-oss:20b`, untested here), and grow the labeled set toward the guide's 500 cases.

## Project layout

```
run.py                 seed | demo | serve | eval
caseagent/
  jobs.py              event handlers and the job selector
  guardrails.py        input, action and output checks
  tools.py             the seven agent tools
  prompts.py           one prompt and JSON schema per job
  assist.py            tool-calling chat for reps
  service.py           human decisions and metrics
  server.py            web server, event queue, SLA timer
  llm.py  db.py        Ollama client and storage
  static/index.html    rep screen
data/                  eval sets
tests/                 guardrail and workflow tests
```

## Not built yet

- Real CRM and email connectors
- The Human Escalation Agent (only alerts and an `Escalations` queue stand in for it)
- Authentication, roles and multi-user support
- A persistent job queue (queued jobs are lost if the server stops)
- Attachments, and business-hours SLA calendars

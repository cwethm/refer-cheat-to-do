# Plan: Nextcloud + Huginn + LocalAI

## Status

**APPROVED (merged in PR #35).** Records a change of direction. The old roadmap and slice contracts are archived in
`docs/archive/`. Nothing here has been built yet.

## Concept

- **Nextcloud** holds the data as Markdown files (the source of truth, versioned and backed up).
- **Huginn** is the background watcher: it schedules, detects changes and triggers work.
- **A worker script** does the real work (WebDAV I/O, LocalAI calls, validation, proposal writing).
- **LocalAI** structures and summarises; it only ever *proposes* changes.
- **A minimal viewer** (a trimmed-down version of the existing CakePHP `/app` client) lets the owner
  browse active tasks and research threads on phone or desktop.

A human accepts every machine-made change. The bot never silently edits a human-authored file.

## Decisions already made

| Decision | Choice |
| --- | --- |
| Existing CakePHP app | Keep as a thin viewer over Nextcloud files; abandon other code unless salvageable |
| Viewer | Trimmed revision of the existing `/app` client |
| MVP record types | **Tasks** and **research threads** only |
| Huginn | Yes (MIT licence acceptable) |
| Other record types (cards, cheat sheets, discussions, events, people, needs, plans) | Deferred; designs in `docs/archive/intended-use.md` remain the reference |

## Architecture

```mermaid
flowchart LR
  H[Human: Nextcloud app / viewer] -->|edit, accept| N[(Nextcloud files)]
  V[Viewer: CakePHP proxy + PWA] -->|WebDAV read, ETag-guarded write| N
  U[Huginn] -->|PROPFIND changes| N
  U -->|trigger| W[Worker script]
  W -->|read/write proposals + index| N
  W -->|prompt + schema| L[LocalAI]
```

## File model

The detailed, authoritative definition is [schema-1.md](schema-1.md) (proposed; frozen after the
Phase 1 samples validate it). The outline below is a summary.

One Markdown file per record, YAML front matter, stable `id`.

```
tasks/<id>-<slug>.md        type: task    status: open|doing|done|dropped  due, tags, thread
threads/<id>-<slug>.md      type: thread  status: active|parked|closed     tags, links
inbox/                      raw notes awaiting processing
proposals/                  machine-made change proposals awaiting review
index.json                  generated list index (rebuildable, never hand-edited)
```

Rules:
- Front-matter schema is versioned (`schema: 1`) and validated by the worker.
- `index.json` is derived; losing it loses nothing.
- Records link by `id`, not by path, so renames are safe.

## Write safety 

1. Dedicated Nextcloud bot account with access only to the shared folders.
2. Bot output goes to `proposals/` as a file naming the target path, the target ETag and a diff.
3. Accepting a proposal does a `PUT` with `If-Match: <etag>`; a mismatch means the human edited
   meanwhile and the proposal is marked stale, never forced.
4. Bot writes carry a marker so Huginn ignores its own changes (no trigger loops).
5. Nextcloud file versioning and backups stay on.

## Components

### Viewer (salvage and trim)
- Views: Active tasks, Research threads, Search, Pending proposals. Filters by tag and status; rendered Markdown detail.
- Quick actions: mark task done, append a note. Both use the proposal/ETag path.
- CakePHP server-side proxy keeps the Nextcloud app password off the browser.
- Reads `index.json` for lists; fetches the file for detail.
- Salvage: session auth, `/app` client shell, security test suite, e2e harness, CI.
- Remove or freeze: domain tables, capability model, libraries, notebooks, cross-context requests.

### Worker
- Small, versioned, unit-tested script (Python).
- Commands: `reindex`, `process-inbox`, `apply-proposal`.
- Validates every LocalAI response against the record schema before writing a proposal.

### Huginn
- Scheduler + Shell Command agents invoking the worker.
- Change detection by `PROPFIND` ETag comparison.
- No business logic inside Huginn.

### LocalAI
- One model setting, swappable. Small single-file tasks with schema-constrained output.
- Before committing to a model, run about 10 real notes through candidates and compare.

## Phases (principles; slices to be written after approval)

1. **Schema and layout** — finalise front matter and folders; hand-written sample files.
2. **Viewer over samples** — validate the schema by using it; phone-first.
3. **Worker and reindex** — `index.json` generation, WebDAV read/write with ETags.
4. **Huginn wiring** — change detection and triggers, loop protection.
5. **LocalAI proposals** — inbox processing, task extraction from notes, review flow.

## Decisions on earlier open questions

- **Worker language: Python.** Reusable, portable and cross-platform. The CakePHP viewer talks to it
  through a thin interface layer (a CLI with JSON in/out, or a localhost HTTP endpoint), so the
  worker is independent of the viewer's stack.
- **Placement:** Huginn runs on the same Debian host as YunoHost. The worker runs there too.
- **Search:** a basic RDF vocabulary describes records; `index.json` (and an equivalent Turtle/JSON-LD
  export) supports front-matter and title search now. A semantic triplestore is a future option that
  this schema is designed not to block.

## Terms

- **Worker:** the small Python program that does the actual jobs: read/write Nextcloud over WebDAV,
  call LocalAI, validate output, write proposals, rebuild the index. Huginn only decides *when* to run
  it; the viewer never runs it directly.
- **Offline reading ADR:** the client currently forbids storing data in the browser (a security
  rule, enforced by a test). Reading the task list with no signal (e.g. on a phone) needs a service
  worker plus a local cache, which breaks that rule. An ADR is a short written decision stating
  what may be cached, how it is protected and cleared at logout, and that the rule and test are
  amended on purpose. Not needed for the first release; deferred.

## Basic RDF schema (v1)

Vocabulary under a project namespace (`rct:`), reusing Dublin Core and SKOS where possible.

| Property | Meaning | Applies to |
| --- | --- | --- |
| `rdf:type` | `rct:Task` or `rct:Thread` | all |
| `dcterms:identifier` | stable `id` | all |
| `dcterms:title` | title | all |
| `rct:status` | task: open/doing/done/dropped; thread: active/parked/closed | all |
| `dcterms:subject` | tag (SKOS concept) | all |
| `rct:due` | due date | Task |
| `rct:partOfThread` | link from a task to its thread | Task |
| `dcterms:relation` | link to another record by id | all |
| `dcterms:modified` | last modified | all |
| `rct:path` | Nextcloud file path | all |

The front matter maps one-to-one onto these properties. The worker emits `index.json` (for the
viewer) and `index.jsonld` (same data, RDF-ready) from the same source. No triplestore in the MVP.

## Viewer-to-worker interface: Nextcloud is the queue

The viewer never calls the worker. Anything that needs machine work is written as a **job file**
in `jobs/` (or an appended prompt in a thread file). Huginn detects it and runs the worker, and
the result comes back as a proposal. This keeps one interface (WebDAV), makes jobs durable and
auditable, and means no extra network service to secure. The worker is a CLI only (`reindex`,
`run-job`, `apply-proposal`), invoked by Huginn.

## Prompts and remote AI

- The viewer can add a prompt to a thread. That creates a job; LocalAI answers and the answer
  arrives as a proposal appended to the thread after review.
- Each thread carries `ai_policy` in its front matter: `local` (default) or `local+remote`, with an
  optional provider allowlist (e.g. `chatgpt`, `deepseek`).
- `local+remote` runs the same prompt against each allowed provider and LocalAI, then produces a
  proposal that compares the answers side by side and a refined synthesis. It can also be offered
  as an escalation when LocalAI's answer fails validation or is flagged low-confidence.
- Safeguards: remote use is opt-in per thread, never global; the worker sends only the prompt and
  the thread context the owner approved; API keys live only on the server; every remote call is
  logged in the job file (provider, time, what was sent).
- Caveat: duck.ai has no official API, so it is excluded until a supported interface exists.
  ChatGPT and DeepSeek need API accounts.
- Caveat: threads containing sensitive or personal information about third parties should stay
  `local`; the viewer should warn when enabling remote use.

## Remote providers and escalation (decided)

- **Providers:** `openai` and `deepseek` for general inquiry threads; `kilo` (kilo.ai) reserved for
  coding-specific threads only. duck.ai is excluded (no official API); it can be revisited if a
  paid, supported interface appears.
- **Escalation is never automatic.** When LocalAI fails validation or is flagged low-confidence, the
  viewer shows an "Ask remote providers" button; nothing leaves the server until the owner taps it.
  The tap writes a job naming the providers, and the worker logs what was sent.

- **Default policy:** every thread starts as `local`. Remote use is enabled per thread by the owner.
- **Spending cap:** a monthly cap on remote API spend, enforced by the worker. The worker keeps a
  running total in a spend ledger (`jobs/spend.json`), estimates each job's cost before sending, and
  refuses (with a visible message in the viewer) any job that would exceed the cap. The cap amount
  is configuration, set by the owner; the cap resets at the start of each month. **Decided: US$10 per
  month, combined across providers, with a warning at 80%.** Also set hard limits in each provider's own
  dashboard as a second safeguard.

## Remaining open questions

- Which LocalAI model to keep. The owner is trying `qwen3.8-27b-jumbo-fusion-q4` on a CPU-only
  machine (8 cores, 23 GB RAM, no GPU). It will be compared with a smaller model by the L1 bake-off
  (`docs/slices/localai-1-inbox-task-proposals.md`) on measured time per note and answer quality.
- Freezing schema 1 happens after Phase 1 sample files and viewer validate it.

## What happens to the old roadmap

Slices 22–36 are superseded by this plan once approved. Their contracts are kept as design
reference, not as a build order.

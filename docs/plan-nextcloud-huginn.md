# Plan: Nextcloud + Huginn + LocalAI

## Status

**DRAFT for owner review.** Proposes a change of direction. Until approved, `docs/archive/roadmap.md` and
the slice contracts remain as they are; nothing here has been built.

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
- Views: Active tasks, Research threads, Search. Filters by tag and status; rendered Markdown detail.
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

## Remaining open questions

- Interface layer between viewer and worker: CLI with JSON, or local HTTP?
- Does the viewer ever call LocalAI-backed actions directly, or only read files and accept proposals?

## What happens to the old roadmap

Slices 22–36 are superseded by this plan once approved. Their contracts are kept as design
reference, not as a build order.

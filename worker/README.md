# Worker (Phase 1: schema validator)

Python reference code for the Nextcloud/Huginn plan (`docs/plan-nextcloud-huginn.md`).
Currently only validates files against `docs/schema-1.md`.

```
pip install -r requirements.txt
python -m rct validate ../samples/RCT-test
python -m unittest discover -s tests -t .
```

`samples/RCT-test/` mirrors the layout of the Nextcloud test share.

## Reindex

`python -m rct reindex <share-folder>` writes `index.json` (tasks, threads, jobs, proposals and a
`problems` list) used by the viewer. Output is deterministic. Regenerate the sample index with
`cd worker && python3 -m rct reindex ../samples/RCT-test`.

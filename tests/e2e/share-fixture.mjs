/**
 * The throwaway share the browser run reads and queues jobs into.
 *
 * `resetShare()` replaces its contents with a fresh copy of `samples/RCT-test`, so specs that
 * create job files start from the same files and never write into `samples/` itself.
 */
import { cp, mkdir, readdir, readFile, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { repositoryRoot, shareDirectory } from './environment.mjs';

const sampleShare = join(repositoryRoot, 'samples', 'RCT-test');

export async function resetShare() {
    await mkdir(shareDirectory, { recursive: true });
    for (const name of await readdir(shareDirectory)) {
        await rm(join(shareDirectory, name), { recursive: true, force: true });
    }
    await cp(sampleShare, shareDirectory, { recursive: true });
}

/** Names of the files in the share's `jobs/` folder, sorted. */
export async function jobFiles() {
    return (await readdir(join(shareDirectory, 'jobs'))).sort();
}

/** A job file split into its front matter (flat `key: value` pairs) and body. */
export async function readJob(name) {
    const raw = await readFile(join(shareDirectory, 'jobs', name), 'utf8');
    const match = /^---\n([\s\S]*?)\n---\n([\s\S]*)$/.exec(raw);
    if (match === null) {
        throw new Error(`${name} has no front matter.`);
    }
    const keys = [];
    const front = {};
    for (const line of match[1].split('\n')) {
        const separator = line.indexOf(': ');
        keys.push(line.slice(0, separator));
        front[line.slice(0, separator)] = line.slice(separator + 2);
    }

    return { raw, front, keys, body: match[2] };
}

async function editIndex(change) {
    const path = join(shareDirectory, 'index.json');
    const index = JSON.parse(await readFile(path, 'utf8'));
    change(index);
    await writeFile(path, JSON.stringify(index, null, 2));
}

/** A proposal the worker has made and the owner has not decided yet. */
export async function addPendingProposal(id = 'p-0002') {
    const path = `proposals/${id}-pending.md`;
    await writeFile(join(shareDirectory, path), [
        '---',
        'schema: 1',
        'type: proposal',
        `id: ${id}`,
        'operation: append',
        'target_id: th-0001',
        'status: pending',
        'created: 2026-11-29T09:00:00Z',
        '---',
        '## Proposed content',
        '',
        'Try a shared request board at the next meeting.',
        '',
    ].join('\n'));
    await editIndex((index) => {
        index.proposals.push({
            id,
            type: 'proposal',
            path,
            status: 'pending',
            operation: 'append',
            target_id: 'th-0001',
            created: '2026-11-29T09:00:00+00:00',
            tags: [],
        });
    });
}

/** A job entry as the worker's reindex would list it. */
export async function addIndexJob(entry) {
    await editIndex((index) => {
        index.jobs.push({ type: 'job', attempts: 0, tags: [], ...entry });
    });
}

/** Give a thread a note whose text tries to become markup, as a pasted or hostile note might. */
export async function addHostileNote(text) {
    const path = join(shareDirectory, 'threads', 'th-0001-mutual-aid-models.md');
    const raw = await readFile(path, 'utf8');
    await writeFile(path, `${raw}\n<!-- rct:prompt id=q-0002 job=j-0002 by=owner at=2026-11-29T10:00:00Z -->\nAny news?\n<!-- rct:note by=owner at=2026-11-29T10:01:00Z -->\n${text}\n<!-- rct:end -->\n`);
}

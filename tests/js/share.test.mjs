import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import {
    activeTasks,
    activeThreads,
    applyRequest,
    cleanJobText,
    collectTags,
    countText,
    formatAge,
    isOverdue,
    jobAgeText,
    jobKindLabel,
    jobStatusLabel,
    jobTextProblem,
    jobsForTarget,
    mergeJobs,
    noteRequest,
    parseExchanges,
    parseInline,
    parseMarkdown,
    pendingProposals,
    promptRequest,
    queueJobs,
    queueSummary,
    queuedJob,
    queuedNotice,
    recordKind,
    rejectRequest,
    requestStateText,
    searchIndex,
    shareRecordUrl,
    statusRequest,
    targetLabel,
    taskStatusAction,
} from '../../webroot/js/share.mjs';

const index = JSON.parse(readFileSync(new URL('../../samples/RCT-test/index.json', import.meta.url), 'utf8'));

test('active tasks exclude done and filter by tag', () => {
    assert.deepEqual(activeTasks(index).map((t) => t.id).sort(), ['t-0001', 't-0002']);
    assert.deepEqual(activeTasks(index, { tag: 'research' }).map((t) => t.id), ['t-0002']);
    assert.deepEqual(activeTasks(index, { status: 'open' }).map((t) => t.id), ['t-0001']);
});

test('active tasks sort due dates first, undated last', () => {
    const items = { tasks: [
        { id: 't-0001', status: 'open', title: 'B' },
        { id: 't-0002', status: 'open', title: 'A', due: '2026-12-02' },
        { id: 't-0003', status: 'open', title: 'C', due: '2026-12-01' },
    ] };
    assert.deepEqual(activeTasks(items).map((t) => t.id), ['t-0003', 't-0002', 't-0001']);
});

test('threads include active and parked, newest first', () => {
    const ids = activeThreads(index).map((t) => t.id);
    assert.deepEqual([...ids].sort(), ['th-0001', 'th-0002']);
    assert.deepEqual(activeThreads(index, { status: 'parked' }).map((t) => t.id), ['th-0002']);
});

test('malformed indexes yield empty lists', () => {
    assert.deepEqual(activeTasks(null), []);
    assert.deepEqual(activeThreads({ threads: 'x' }), []);
    assert.deepEqual(pendingProposals({}), []);
});

test('search matches title, tag and id, case-insensitively', () => {
    assert.ok(searchIndex(index, 'MUTUAL').some((i) => i.id === 'th-0001'));
    assert.ok(searchIndex(index, 'outreach').some((i) => i.id === 't-0001'));
    assert.deepEqual(searchIndex(index, 't-0002').map((i) => i.id), ['t-0002']);
    assert.deepEqual(searchIndex(index, '  '), []);
});

test('collectTags is unique and sorted', () => {
    assert.deepEqual(collectTags([{ tags: ['b', 'a'] }, { tags: ['a'] }, {}]), ['a', 'b']);
});

test('shareRecordUrl accepts record ids only', () => {
    assert.equal(shareRecordUrl('th-0001'), '/api/share/records/th-0001');
    for (const bad of ['../x', 'q-0001', 't-1', '', null, 't-0001/../']) {
        assert.throws(() => shareRecordUrl(bad));
    }
});

const BLOCK = [
    'Intro',
    '<!-- rct:prompt id=q-0001 job=j-0001 by=owner at=2026-11-28T12:00:00Z -->',
    'What now?',
    '<!-- rct:answer id=a-0001 prompt=q-0001 by=localai status=accepted -->',
    'Do this.',
    '<!-- rct:end -->',
].join('\n');

test('parseExchanges reads prompt and answer blocks', () => {
    const parts = parseExchanges(BLOCK);
    assert.equal(parts[0].kind, 'markdown');
    assert.equal(parts[1].kind, 'exchange');
    assert.equal(parts[1].prompt.text, 'What now?');
    assert.equal(parts[1].entries[0].attributes.status, 'accepted');
    assert.equal(parts[1].entries[0].text, 'Do this.');
});

test('parseExchanges tolerates markers reflowed onto one line', () => {
    const flat = BLOCK.replace(/\n/g, ' ');
    const exchange = parseExchanges(flat).find((p) => p.kind === 'exchange');
    assert.equal(exchange.prompt.text, 'What now?');
    assert.equal(exchange.entries[0].text, 'Do this.');
});

test('markdown never passes HTML through as markup', () => {
    const blocks = parseMarkdown('<script>alert(1)</script>\n\n- one\n- two\n\n```\n<b>x</b>\n```');
    assert.equal(blocks[0].text, '<script>alert(1)</script>');
    assert.ok(blocks.some((b) => b.type === 'code' && b.text === '<b>x</b>'));
    assert.ok(parseInline('<img src=x onerror=1>').every((s) => s.type === 'text'));
});

test('inline links are limited to http(s)', () => {
    const segments = parseInline('[ok](https://a.example) [bad](javascript:alert(1))');
    assert.equal(segments.filter((s) => s.type === 'link').length, 1);
});

test('request builders produce exactly the bodies the server accepts', () => {
    assert.deepEqual(applyRequest('p-0051'), { kind: 'apply', target: 'p-0051' });
    assert.deepEqual(rejectRequest('p-0051'), { kind: 'reject', target: 'p-0051' });
    assert.deepEqual(statusRequest('t-0042', 'open', 'done'), {
        kind: 'edit', target: 't-0042', action: 'set_status', from: 'open', to: 'done',
    });
    assert.deepEqual(statusRequest('th-0007', 'active', 'parked').to, 'parked');
    assert.deepEqual(noteRequest('t-0042', '  Call back.\r\n'), {
        kind: 'edit', target: 't-0042', action: 'append_note', text: 'Call back.',
    });
    assert.deepEqual(promptRequest('th-0007', 'What next?'), { kind: 'prompt', target: 'th-0007', text: 'What next?' });
});

test('request builders refuse ids and statuses the server would refuse', () => {
    assert.throws(() => applyRequest('t-0001'), /proposal id/);
    assert.throws(() => rejectRequest('../p-0001'), /proposal id/);
    assert.throws(() => statusRequest('p-0001', 'open', 'done'), /task or thread id/);
    assert.throws(() => statusRequest('t-0001', 'open', 'closed'), /valid status/);
    assert.throws(() => statusRequest('th-0001', 'open', 'done'), /valid status/);
    assert.throws(() => statusRequest('t-0001', 'open', 'open'), /already/);
    assert.throws(() => noteRequest('p-0001', 'x'), /task or thread id/);
    assert.throws(() => promptRequest('t-0001', 'x'), /thread id/);
    assert.throws(() => noteRequest('t-0001', '   '), /Write a note/);
});

test('job text is cleaned and measured like the server does', () => {
    assert.equal(cleanJobText('  a\r\nb\rc\u0000\u0007\td  '), 'a\nb\nc\td');
    assert.equal(jobTextProblem('ok', 'note'), '');
    assert.match(jobTextProblem(' \n', 'note'), /Write a note/);
    assert.match(jobTextProblem('', 'prompt'), /Write a question/);
    assert.equal(jobTextProblem('a'.repeat(2000), 'note'), '');
    assert.match(jobTextProblem('a'.repeat(2001), 'note'), /2,000 characters or fewer; it is 2,001/);
    assert.equal(jobTextProblem('a'.repeat(4000), 'prompt'), '');
    assert.match(jobTextProblem('a'.repeat(4001), 'prompt'), /4,000/);
    // Characters, not UTF-16 units: 2,000 emoji are within the note limit.
    assert.equal(jobTextProblem('\u{1F600}'.repeat(2000), 'note'), '');
    assert.equal(countText('  hi  ', 2000), '2 of 2,000 characters');
});

test('a task offers Mark done or Reopen, nothing else', () => {
    assert.deepEqual(taskStatusAction('open'), { to: 'done', label: 'Mark done' });
    assert.deepEqual(taskStatusAction('doing'), { to: 'done', label: 'Mark done' });
    assert.deepEqual(taskStatusAction('done'), { to: 'open', label: 'Reopen' });
    assert.deepEqual(taskStatusAction('dropped'), { to: 'open', label: 'Reopen' });
    assert.equal(taskStatusAction('active'), null);
    assert.equal(taskStatusAction(undefined), null);
});

test('record kind comes from the type, then the id', () => {
    assert.equal(recordKind({ type: 'thread', id: 'th-0001' }), 'thread');
    assert.equal(recordKind({ id: 'th-0001' }), 'thread');
    assert.equal(recordKind({}, 't-0001'), 'task');
    assert.equal(recordKind({ type: 'job' }, 'p-0001'), 'proposal');
    assert.equal(recordKind(null, 'x-1'), '');
});

test('job labels say what a job does and how it stands', () => {
    assert.equal(jobKindLabel({ kind: 'apply' }), 'Accept proposal');
    assert.equal(jobKindLabel({ kind: 'reject' }), 'Reject proposal');
    assert.equal(jobKindLabel({ kind: 'prompt' }), 'Ask local AI');
    assert.equal(jobKindLabel({ kind: 'edit', action: 'set_status' }), 'Change status');
    assert.equal(jobKindLabel({ kind: 'edit', action: 'append_note' }), 'Add a note');
    assert.equal(jobKindLabel({ kind: 'edit' }), 'Edit');
    assert.equal(jobKindLabel({ kind: 'mystery' }), 'Job');
    assert.equal(jobStatusLabel({ status: 'queued' }), 'Queued');
    assert.equal(jobStatusLabel({ status: 'running' }), 'Running');
    assert.equal(jobStatusLabel({ status: 'failed', reason: 'stale' }), 'Failed: stale');
    assert.equal(jobStatusLabel({ status: 'failed' }), 'Failed');
    assert.equal(jobStatusLabel({ status: 'done', reason: 'already accepted' }), 'Done (already accepted)');
    assert.equal(jobStatusLabel({ status: 'paused' }), 'paused');
});

test('a record shows its request as one plain line', () => {
    assert.equal(requestStateText({ id: 'j-0310', kind: 'apply', status: 'queued' }), 'Accept requested (j-0310)');
    assert.equal(requestStateText({ id: 'j-0310', kind: 'reject', status: 'running' }), 'Reject in progress (j-0310)');
    assert.equal(requestStateText({ id: 'j-0311', kind: 'edit', action: 'set_status', status: 'done' }), 'Status change done (j-0311)');
    assert.equal(
        requestStateText({ id: 'j-0312', kind: 'edit', action: 'append_note', status: 'failed', reason: 'stale' }),
        'Note failed: stale (j-0312)',
    );
    assert.equal(requestStateText({ id: 'j-0313', kind: 'prompt', status: 'queued' }), 'Question requested (j-0313)');
});

test('jobs are found by the record they concern', () => {
    const jobs = [
        { id: 'j-0001', kind: 'prompt', target: 'th-0001', status: 'done' },
        { id: 'j-0003', kind: 'escalate', target: 'th-0002', status: 'queued' },
        { id: 'j-0004', kind: 'apply', target: 'p-0002', status: 'queued' },
    ];
    assert.deepEqual(jobsForTarget(jobs, 'th-0001').map((job) => job.id), ['j-0001']);
    assert.deepEqual(jobsForTarget(jobs, 'p-0009'), []);
    assert.deepEqual(jobsForTarget(null, 'p-0002'), []);
});

test('jobs queued from this page merge with the index, which wins once it lists them', () => {
    const fromIndex = [{ id: 'j-0003', status: 'running' }, { id: 'j-0010', status: 'queued' }];
    const local = [{ id: 'j-0010', status: 'queued', local: true }, { id: 'j-0011', status: 'queued', local: true }];
    const merged = mergeJobs(fromIndex, local);
    assert.deepEqual(merged.map((job) => job.id), ['j-0011', 'j-0010', 'j-0003']);
    assert.equal(merged.find((job) => job.id === 'j-0010').local, undefined);
    assert.deepEqual(mergeJobs(undefined, undefined), []);
});

test('the response to a queued request becomes a queued job without inventing a result', () => {
    const request = { kind: 'edit', target: 't-0001', action: 'append_note', text: 'x' };
    const job = queuedJob({ id: 'j-0310', kind: 'edit', status: 'queued' }, request, Date.UTC(2026, 10, 29, 12));
    assert.deepEqual(job, {
        id: 'j-0310', kind: 'edit', target: 't-0001', action: 'append_note', status: 'queued', created: '2026-11-29T12:00:00.000Z',
    });
    assert.equal(queuedJob({}, { kind: 'apply', target: 'p-0001' }).status, 'queued');
    assert.equal('text' in job, false);
});

test('the queue shows what is unfinished and the last 14 days of what is finished', () => {
    const now = Date.parse('2026-11-29T12:00:00Z');
    const jobs = [
        { id: 'j-0001', status: 'done', updated: '2026-11-10T00:00:00Z' },
        { id: 'j-0002', status: 'done', updated: '2026-11-20T00:00:00Z' },
        { id: 'j-0003', status: 'done' },
        { id: 'j-0004', status: 'queued', created: '2026-10-01T00:00:00Z' },
        { id: 'j-0005', status: 'failed', reason: 'stale', updated: '2026-10-01T00:00:00Z' },
        { id: 'j-0006', status: 'running' },
        { id: 'j-0007', status: 'queued' },
        { id: 'j-0008', status: 'mystery' },
    ];
    assert.deepEqual(
        queueJobs(jobs, now).map((job) => job.id),
        ['j-0005', 'j-0006', 'j-0007', 'j-0004', 'j-0008', 'j-0003', 'j-0002'],
    );
    assert.equal(queueSummary(queueJobs(jobs, now)), '1 failed, 1 running, 2 queued, 1 other, 2 done');
    assert.equal(queueSummary([]), 'No jobs');
});

test('the queue sample from the share lists its queued job and its finished one', () => {
    const now = Date.parse('2026-11-29T12:00:00Z');
    assert.deepEqual(queueJobs(index.jobs, now).map((job) => job.id), ['j-0003', 'j-0001']);
    assert.equal(targetLabel(index, 'th-0002'), 'Meeting facilitation techniques (th-0002)');
    assert.equal(targetLabel(index, 'p-9999'), 'p-9999');
});

test('job age reads in minutes, hours and days and flags a job nobody picked up', () => {
    const now = Date.parse('2026-11-29T12:00:00Z');
    assert.equal(formatAge('2026-11-29T11:59:50Z', now), 'just now');
    assert.equal(formatAge('2026-11-29T12:05:00Z', now), 'just now');
    assert.equal(formatAge('2026-11-29T11:55:00Z', now), '5 min ago');
    assert.equal(formatAge('2026-11-29T09:00:00Z', now), '3 h ago');
    assert.equal(formatAge('2026-11-26T12:00:00Z', now), '3 d ago');
    assert.equal(formatAge('soon', now), '');
    assert.equal(jobAgeText({ status: 'queued', created: '2026-11-29T11:55:00Z' }, now), 'created 5 min ago');
    assert.equal(jobAgeText({ status: 'running', created: '2026-11-29T11:00:00Z', updated: '2026-11-29T11:58:00Z' }, now), 'updated 2 min ago');
    assert.equal(jobAgeText({ status: 'done' }, now), '');
    assert.equal(isOverdue({ status: 'queued', created: '2026-11-29T11:45:00Z' }, now), true);
    assert.equal(isOverdue({ status: 'queued', created: '2026-11-29T11:55:00Z' }, now), false);
    assert.equal(isOverdue({ status: 'running', created: '2026-11-29T10:00:00Z' }, now), false);
    assert.equal(isOverdue({ status: 'queued' }, now), false);
});

test('what a person is told after queuing says it is queued, not done', () => {
    assert.match(queuedNotice({ kind: 'apply' }, 'j-0310'), /^Queued as j-0310, not done yet\. .*two minutes/);
    assert.match(queuedNotice({ kind: 'prompt' }, 'j-0311'), /^Queued as j-0311, not answered yet\..*Proposals/);
    assert.match(queuedNotice({ kind: 'edit' }, ''), /^Queued, not done yet/);
});

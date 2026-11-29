import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import {
    activeTasks,
    activeThreads,
    collectTags,
    parseExchanges,
    parseInline,
    parseMarkdown,
    pendingProposals,
    searchIndex,
    shareRecordUrl,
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

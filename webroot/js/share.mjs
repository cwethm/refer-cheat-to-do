/**
 * Read-only views over the Nextcloud share (slice V1).
 *
 * The share is untrusted text. Everything is inserted through `textContent`; Markdown and
 * exchange markers are parsed into plain data first and never emitted as HTML.
 */

export const SHARE_INDEX_URL = '/api/share/index';
export const SHARE_ID_PATTERN = /^(th|t|j|p)-\d{4,}$/;
export const ACTIVE_TASK_STATUSES = ['open', 'doing'];
export const ACTIVE_THREAD_STATUSES = ['active', 'parked'];
export const SHARE_VIEWS = ['share-tasks', 'share-threads', 'share-search', 'share-proposals'];

const MARKER_PATTERN = /<!--\s*rct:(\w+)\b([^>]*?)-->/g;

export function shareRecordUrl(id) {
    if (typeof id !== 'string' || !SHARE_ID_PATTERN.test(id)) {
        throw new Error('That is not a valid record id.');
    }

    return `/api/share/records/${encodeURIComponent(id)}`;
}

const list = (value) => (Array.isArray(value) ? value.filter((item) => item && typeof item === 'object') : []);
const tagsOf = (item) => (Array.isArray(item.tags) ? item.tags.filter((tag) => typeof tag === 'string') : []);
const textOf = (value) => (typeof value === 'string' ? value : '');

export function collectTags(items) {
    return [...new Set(items.flatMap(tagsOf))].sort((a, b) => a.localeCompare(b));
}

function matchesFilters(item, { status = '', tag = '' }) {
    return (status === '' || item.status === status) && (tag === '' || tagsOf(item).includes(tag));
}

/** Open and doing tasks, soonest due first, undated last, then by title. */
export function activeTasks(index, filters = {}) {
    return list(index?.tasks)
        .filter((task) => ACTIVE_TASK_STATUSES.includes(task.status) && matchesFilters(task, filters))
        .sort((a, b) => {
            const dueA = textOf(a.due);
            const dueB = textOf(b.due);
            if (dueA !== dueB) {
                return dueA === '' ? 1 : dueB === '' ? -1 : dueA.localeCompare(dueB);
            }

            return textOf(a.title).localeCompare(textOf(b.title));
        });
}

/** Active and parked threads, most recently modified first, then by title. */
export function activeThreads(index, filters = {}) {
    return list(index?.threads)
        .filter((thread) => ACTIVE_THREAD_STATUSES.includes(thread.status) && matchesFilters(thread, filters))
        .sort((a, b) => {
            const modifiedA = textOf(a.modified);
            const modifiedB = textOf(b.modified);
            if (modifiedA !== modifiedB) {
                return modifiedB.localeCompare(modifiedA);
            }

            return textOf(a.title).localeCompare(textOf(b.title));
        });
}

export function pendingProposals(index) {
    return list(index?.proposals)
        .filter((proposal) => proposal.status === 'pending')
        .sort((a, b) => textOf(b.created).localeCompare(textOf(a.created)));
}

/** Match title, tags and id across tasks, threads and proposals. */
export function searchIndex(index, query) {
    const needle = String(query ?? '').trim().toLowerCase();
    if (needle === '') {
        return [];
    }

    return [...list(index?.tasks), ...list(index?.threads), ...list(index?.proposals)].filter((item) => {
        const haystack = [textOf(item.id), textOf(item.title), textOf(item.target_id), ...tagsOf(item)];

        return haystack.some((value) => value.toLowerCase().includes(needle));
    });
}

function parseAttributes(raw) {
    const attributes = {};
    for (const match of raw.matchAll(/(\w+)=(\S+)/g)) {
        attributes[match[1]] = match[2];
    }

    return attributes;
}

/**
 * Split a thread body into Markdown parts and exchanges. Markers are matched anywhere in the
 * text, so an editor that reflows them onto one line still parses.
 */
export function parseExchanges(body) {
    const parts = [];
    let exchange = null;
    let cursor = 0;
    let current = null;

    const flush = (end) => {
        const text = body.slice(cursor, end).trim();
        if (current !== null) {
            current.text = text;
        } else if (text !== '') {
            parts.push({ kind: 'markdown', text });
        }
    };

    for (const match of body.matchAll(MARKER_PATTERN)) {
        const [marker, kind, rawAttributes] = match;
        flush(match.index);
        cursor = match.index + marker.length;
        current = null;
        const attributes = parseAttributes(rawAttributes);

        if (kind === 'prompt') {
            exchange = { kind: 'exchange', prompt: { attributes, text: '' }, entries: [] };
            parts.push(exchange);
            current = exchange.prompt;
        } else if ((kind === 'answer' || kind === 'note') && exchange !== null) {
            current = { kind, attributes, text: '' };
            exchange.entries.push(current);
        } else if (kind === 'end') {
            exchange = null;
        }
    }
    flush(body.length);

    return parts;
}

/** Inline segments: plain text, `code`, **strong**, *emphasis* and http(s) links. */
export function parseInline(text) {
    const segments = [];
    const pattern = /`([^`]+)`|\*\*([^*]+)\*\*|\*([^*\s][^*]*)\*|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g;
    let cursor = 0;
    for (const match of text.matchAll(pattern)) {
        if (match.index > cursor) {
            segments.push({ type: 'text', text: text.slice(cursor, match.index) });
        }
        if (match[1] !== undefined) {
            segments.push({ type: 'code', text: match[1] });
        } else if (match[2] !== undefined) {
            segments.push({ type: 'strong', text: match[2] });
        } else if (match[3] !== undefined) {
            segments.push({ type: 'em', text: match[3] });
        } else {
            segments.push({ type: 'link', text: match[4], href: match[5] });
        }
        cursor = match.index + match[0].length;
    }
    if (cursor < text.length) {
        segments.push({ type: 'text', text: text.slice(cursor) });
    }

    return segments;
}

/** Block structure for a small Markdown subset. Raw HTML is plain text, never markup. */
export function parseMarkdown(text) {
    const blocks = [];
    const lines = String(text ?? '').replace(/\r\n?/g, '\n').split('\n');
    let paragraph = [];
    let listBlock = null;

    const endParagraph = () => {
        if (paragraph.length > 0) {
            blocks.push({ type: 'paragraph', text: paragraph.join(' ') });
            paragraph = [];
        }
    };
    const endList = () => {
        listBlock = null;
    };

    for (let i = 0; i < lines.length; i += 1) {
        const line = lines[i];
        const fence = /^```/.exec(line);
        if (fence) {
            endParagraph();
            endList();
            const code = [];
            i += 1;
            while (i < lines.length && !/^```/.test(lines[i])) {
                code.push(lines[i]);
                i += 1;
            }
            blocks.push({ type: 'code', text: code.join('\n') });
            continue;
        }
        const heading = /^(#{1,6})\s+(.*\S)\s*$/.exec(line);
        if (heading) {
            endParagraph();
            endList();
            blocks.push({ type: 'heading', level: heading[1].length, text: heading[2] });
            continue;
        }
        const item = /^\s*(?:([-*])|(\d+)\.)\s+(.*)$/.exec(line);
        if (item) {
            endParagraph();
            const ordered = item[2] !== undefined;
            if (listBlock === null || listBlock.ordered !== ordered) {
                listBlock = { type: 'list', ordered, items: [] };
                blocks.push(listBlock);
            }
            listBlock.items.push(item[3]);
            continue;
        }
        if (line.trim() === '') {
            endParagraph();
            endList();
            continue;
        }
        endList();
        paragraph.push(line.trim());
    }
    endParagraph();

    return blocks;
}

export function formatShareDate(value) {
    const date = new Date(value);

    return Number.isNaN(date.getTime()) ? textOf(value) : date.toLocaleDateString(undefined, {
        year: 'numeric', month: 'short', day: 'numeric',
    });
}

const make = (tag, className = '', text = null) => {
    const element = document.createElement(tag);
    if (className) {
        element.className = className;
    }
    if (text !== null) {
        element.textContent = text;
    }

    return element;
};

function renderInline(parent, text) {
    for (const segment of parseInline(text)) {
        if (segment.type === 'text') {
            parent.append(document.createTextNode(segment.text));
        } else if (segment.type === 'link') {
            const anchor = make('a', '', segment.text);
            anchor.href = segment.href;
            anchor.rel = 'noopener noreferrer';
            anchor.target = '_blank';
            parent.append(anchor);
        } else {
            parent.append(make({ code: 'code', strong: 'strong', em: 'em' }[segment.type], '', segment.text));
        }
    }
}

export function renderMarkdown(container, text) {
    for (const block of parseMarkdown(text)) {
        let element;
        if (block.type === 'heading') {
            element = make(`h${Math.min(block.level + 2, 6)}`);
            renderInline(element, block.text);
        } else if (block.type === 'list') {
            element = make(block.ordered ? 'ol' : 'ul', 'share-list');
            for (const itemText of block.items) {
                const item = make('li');
                renderInline(item, itemText);
                element.append(item);
            }
        } else if (block.type === 'code') {
            element = make('pre', 'share-code');
            element.append(make('code', '', block.text));
        } else {
            element = make('p');
            renderInline(element, block.text);
        }
        container.append(element);
    }
}

function renderExchange(container, exchange) {
    const prompt = make('section', 'share-exchange');
    const promptHeading = make('p', 'share-exchange-label', 'Prompt');
    const promptMeta = [exchange.prompt.attributes.by, exchange.prompt.attributes.at]
        .filter(Boolean).join(' · ');
    if (promptMeta !== '') {
        promptHeading.append(make('span', 'share-exchange-meta', ` ${promptMeta}`));
    }
    prompt.append(promptHeading, make('p', 'share-prompt', exchange.prompt.text));

    for (const entry of exchange.entries) {
        const attributes = entry.attributes;
        const label = entry.kind === 'answer'
            ? `Answer (${attributes.status ?? 'unknown'})`
            : 'Note';
        const meta = [attributes.by, attributes.model].filter(Boolean).join(' · ');
        const heading = make('p', 'share-exchange-label', label);
        if (meta !== '') {
            heading.append(make('span', 'share-exchange-meta', ` ${meta}`));
        }
        const body = make('div', `share-entry share-entry-${entry.kind}`);
        renderMarkdown(body, entry.text);
        prompt.append(heading, body);
    }
    container.append(prompt);
}

export function renderBody(container, body, isThread) {
    const parts = isThread ? parseExchanges(body) : [{ kind: 'markdown', text: body }];
    for (const part of parts) {
        if (part.kind === 'exchange') {
            renderExchange(container, part);
        } else {
            renderMarkdown(container, part.text);
        }
    }
}

const TYPE_LABELS = { task: 'Task', thread: 'Thread', proposal: 'Proposal' };

function metaLine(record) {
    const parts = [TYPE_LABELS[record.type] ?? 'Record', record.id];
    if (record.status) {
        parts.push(record.status);
    }
    if (record.due) {
        parts.push(`due ${formatShareDate(record.due)}`);
    }
    if (record.operation) {
        parts.push(record.operation);
    }
    if (record.target_id) {
        parts.push(`target ${record.target_id}`);
    }

    return parts.join(' · ');
}

/**
 * Wire the four views. `requestApi` is the client's same-origin API helper and `onError`
 * handles errors that are not specific to the share (an ended session).
 */
export function createShareViews({ requestApi, onError }) {
    const requests = { index: 0, record: 0 };
    const filters = {
        'share-tasks': { status: '', tag: '' },
        'share-threads': { status: '', tag: '' },
    };
    let query = '';
    let index = null;

    const panel = (view) => document.getElementById(`${view}-view`);
    const part = (view, name) => panel(view).querySelector(`[data-share-${name}]`);

    function showViewError(view, error) {
        if (error.status === 401) {
            onError(error);
            return;
        }
        part(view, 'list').replaceChildren();
        part(view, 'empty').hidden = true;
        part(view, 'summary').textContent = '';
        const message = part(view, 'error');
        message.querySelector('[data-share-error-text]').textContent = error.message
            || 'The share could not be read.';
        message.hidden = false;
    }

    function hideDetail(view) {
        part(view, 'detail').hidden = true;
    }

    async function openRecord(view, id) {
        const token = (requests.record += 1);
        const detail = part(view, 'detail');
        let result;
        try {
            result = await requestApi(shareRecordUrl(id));
        } catch (error) {
            if (token === requests.record) {
                showViewError(view, error);
            }
            return;
        }
        if (token !== requests.record) {
            return;
        }

        const record = result.record ?? {};
        detail.querySelector('[data-share-detail-title]').textContent = record.title || record.id || id;
        detail.querySelector('[data-share-detail-meta]').textContent = metaLine(record);
        detail.querySelector('[data-share-detail-stale]').hidden = result.stale !== true;
        const tags = detail.querySelector('[data-share-detail-tags]');
        tags.replaceChildren(...tagsOf(record).map((tag) => make('li', 'tag-chip', tag)));

        const links = detail.querySelector('[data-share-detail-links]');
        const related = [record.thread, ...(Array.isArray(record.links) ? record.links : []), record.target_id]
            .filter((value) => typeof value === 'string' && SHARE_ID_PATTERN.test(value) && !value.startsWith('j-'));
        links.replaceChildren(...[...new Set(related)].map((target) => {
            const item = make('li');
            const button = make('button', 'button button-quiet', target);
            button.type = 'button';
            button.dataset.shareOpen = target;
            item.append(button);

            return item;
        }));
        links.hidden = related.length === 0;

        const body = detail.querySelector('[data-share-detail-body]');
        body.replaceChildren();
        renderBody(body, textOf(result.body), record.type === 'thread');
        detail.hidden = false;
        detail.querySelector('h3').focus();
    }

    function renderItem(view, record) {
        const item = make('li', 'record-item');
        const heading = make('div', 'record-heading');
        const title = make('h3', '', record.title || record.id);
        const open = make('button', 'button button-quiet', 'Open');
        open.type = 'button';
        open.dataset.shareOpen = record.id;
        open.setAttribute('aria-label', `Open ${record.title || record.id}`);
        heading.append(title, open);
        item.append(heading, make('p', 'record-description', metaLine(record)));
        const tags = tagsOf(record);
        if (tags.length > 0) {
            const tagList = make('ul', 'tag-list');
            tagList.append(...tags.map((tag) => make('li', 'tag-chip', tag)));
            item.append(tagList);
        }

        return item;
    }

    function fillTagSelect(view, items) {
        const select = panel(view).querySelector('[data-share-filter="tag"]');
        if (!select) {
            return;
        }
        const selected = filters[view].tag;
        select.replaceChildren(make('option', '', 'All tags'));
        select.firstChild.value = '';
        for (const tag of collectTags(items)) {
            const option = make('option', '', tag);
            option.value = tag;
            select.append(option);
        }
        select.value = collectTags(items).includes(selected) ? selected : '';
        filters[view].tag = select.value;
    }

    function renderList(view, items, emptyText, summaryText) {
        part(view, 'error').hidden = true;
        part(view, 'summary').textContent = summaryText;
        const empty = part(view, 'empty');
        empty.textContent = emptyText;
        empty.hidden = items.length > 0;
        part(view, 'list').replaceChildren(...items.map((record) => renderItem(view, record)));
    }

    function problemCount(view) {
        const problems = Array.isArray(index?.problems) ? index.problems.length : 0;
        const note = part(view, 'problems');
        if (note) {
            note.hidden = problems === 0;
            note.textContent = problems === 1
                ? '1 file could not be read and is not listed.'
                : `${problems} files could not be read and are not listed.`;
        }
    }

    function render(view) {
        problemCount(view);
        if (view === 'share-tasks') {
            fillTagSelect(view, list(index.tasks));
            const items = activeTasks(index, filters[view]);
            renderList(view, items, 'No active tasks match.', `${items.length} active task${items.length === 1 ? '' : 's'}`);
        } else if (view === 'share-threads') {
            fillTagSelect(view, list(index.threads));
            const items = activeThreads(index, filters[view]);
            renderList(view, items, 'No research threads match.', `${items.length} thread${items.length === 1 ? '' : 's'}`);
        } else if (view === 'share-proposals') {
            const items = pendingProposals(index);
            renderList(view, items, 'No proposals are waiting for review.', `${items.length} pending`);
        } else {
            const items = searchIndex(index, query);
            const empty = query.trim() === ''
                ? 'Type a title, tag or id to search.'
                : 'Nothing matches that search.';
            renderList(view, items, empty, query.trim() === '' ? '' : `${items.length} result${items.length === 1 ? '' : 's'}`);
        }
    }

    async function load(view) {
        const token = (requests.index += 1);
        let data;
        try {
            data = await requestApi(SHARE_INDEX_URL);
        } catch (error) {
            if (token === requests.index) {
                showViewError(view, error);
            }
            return;
        }
        if (token !== requests.index) {
            return;
        }
        index = data;
        hideDetail(view);
        render(view);
    }

    function bind() {
        for (const view of SHARE_VIEWS) {
            const root = panel(view);
            root.addEventListener('click', (event) => {
                const target = event.target.closest('[data-share-open]');
                if (target) {
                    void openRecord(view, target.dataset.shareOpen);
                } else if (event.target.closest('[data-share-retry]')) {
                    void load(view);
                } else if (event.target.closest('[data-share-close]')) {
                    hideDetail(view);
                }
            });
            root.addEventListener('change', (event) => {
                const filter = event.target.dataset?.shareFilter;
                if (filter && index !== null) {
                    filters[view][filter] = event.target.value;
                    hideDetail(view);
                    render(view);
                }
            });
        }
        const searchForm = document.getElementById('share-search-form');
        searchForm.addEventListener('submit', (event) => {
            event.preventDefault();
            query = document.getElementById('share-search-input').value;
            void load('share-search');
        });
    }

    return { bind, loaders: Object.fromEntries(SHARE_VIEWS.map((view) => [view, () => load(view)])) };
}

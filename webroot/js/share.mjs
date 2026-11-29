/**
 * Views over the Nextcloud share (slices V1 and V2).
 *
 * The share is untrusted text. Everything is inserted through `textContent`; Markdown and
 * exchange markers are parsed into plain data first and never emitted as HTML.
 *
 * The only write is a request to create a job file (`POST /api/share/jobs`). A job is
 * queued, not done: nothing here claims a result until the worker has reindexed the share.
 */

export const SHARE_INDEX_URL = '/api/share/index';
export const SHARE_JOBS_URL = '/api/share/jobs';
export const SHARE_ID_PATTERN = /^(th|t|j|p)-\d{4,}$/;
export const ACTIVE_TASK_STATUSES = ['open', 'doing'];
export const ACTIVE_THREAD_STATUSES = ['active', 'parked'];
export const SHARE_VIEWS = ['share-tasks', 'share-threads', 'share-search', 'share-proposals', 'share-queue'];
export const NOTE_MAX_LENGTH = 2000;
export const PROMPT_MAX_LENGTH = 4000;
export const QUEUE_RECENT_DAYS = 14;
export const QUEUE_REFRESH_MS = 20000;
export const QUEUE_OVERDUE_MINUTES = 10;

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

const PROPOSAL_ID = /^p-\d{4,}$/;
const TASK_ID = /^t-\d{4,}$/;
const THREAD_ID = /^th-\d{4,}$/;
const TASK_STATUSES = ['open', 'doing', 'done', 'dropped'];
const THREAD_STATUSES = ['active', 'parked', 'closed'];
const ACTIVE_JOB_STATES = ['queued', 'running'];
const DAY_MS = 24 * 3600 * 1000;

/**
 * The text of a note or question as the server will keep it: newlines normalised, control
 * characters other than newline and tab removed, surrounding whitespace trimmed.
 */
export function cleanJobText(value) {
    return String(value ?? '')
        .replace(/\r\n?/g, '\n')
        .replace(/\p{Cc}/gu, (character) => (character === '\n' || character === '\t' ? character : ''))
        .trim();
}

/** Why a note ('note') or a question ('prompt') cannot be sent, or an empty string. */
export function jobTextProblem(value, kind) {
    const prompt = kind === 'prompt';
    const noun = prompt ? 'question' : 'note';
    const limit = prompt ? PROMPT_MAX_LENGTH : NOTE_MAX_LENGTH;
    const length = [...cleanJobText(value)].length;
    if (length === 0) {
        return `Write a ${noun} first.`;
    }
    if (length > limit) {
        return `Keep the ${noun} to ${limit.toLocaleString('en-US')} characters or fewer; it is ${length.toLocaleString('en-US')}.`;
    }

    return '';
}

function requireId(pattern, id, what) {
    if (typeof id !== 'string' || !pattern.test(id)) {
        throw new Error(`That is not a valid ${what} id.`);
    }

    return id;
}

/** The request body that asks the worker to apply a pending proposal. */
export function applyRequest(proposalId) {
    return { kind: 'apply', target: requireId(PROPOSAL_ID, proposalId, 'proposal') };
}

/** The request body that asks the worker to reject a pending proposal. */
export function rejectRequest(proposalId) {
    return { kind: 'reject', target: requireId(PROPOSAL_ID, proposalId, 'proposal') };
}

/** The request body that changes a task's or thread's status from one value to another. */
export function statusRequest(targetId, from, to) {
    const task = typeof targetId === 'string' && TASK_ID.test(targetId);
    if (!task) {
        requireId(THREAD_ID, targetId, 'task or thread');
    }
    const allowed = task ? TASK_STATUSES : THREAD_STATUSES;
    if (!allowed.includes(from) || !allowed.includes(to)) {
        throw new Error('That is not a valid status.');
    }
    if (from === to) {
        throw new Error('The status is already that.');
    }

    return { kind: 'edit', target: targetId, action: 'set_status', from, to };
}

/** The request body that appends a note to a task or thread. */
export function noteRequest(targetId, text) {
    if (typeof targetId !== 'string' || !(TASK_ID.test(targetId) || THREAD_ID.test(targetId))) {
        throw new Error('That is not a valid task or thread id.');
    }
    const problem = jobTextProblem(text, 'note');
    if (problem !== '') {
        throw new Error(problem);
    }

    return { kind: 'edit', target: targetId, action: 'append_note', text: cleanJobText(text) };
}

/** The request body that puts a question to the local AI about a thread. */
export function promptRequest(threadId, text) {
    requireId(THREAD_ID, threadId, 'thread');
    const problem = jobTextProblem(text, 'prompt');
    if (problem !== '') {
        throw new Error(problem);
    }

    return { kind: 'prompt', target: threadId, text: cleanJobText(text) };
}

/** The one status change offered for a task: finish it, or reopen it. Null when none applies. */
export function taskStatusAction(status) {
    if (ACTIVE_TASK_STATUSES.includes(status)) {
        return { to: 'done', label: 'Mark done' };
    }

    return status === 'done' || status === 'dropped' ? { to: 'open', label: 'Reopen' } : null;
}

/** What the person is told right after a request was queued. */
export function queuedNotice(request, jobId) {
    const id = typeof jobId === 'string' && jobId !== '' ? ` as ${jobId}` : '';
    if (request.kind === 'prompt') {
        return `Queued${id}, not answered yet. The local AI usually needs a few minutes; its answer will appear under Proposals.`;
    }

    return `Queued${id}, not done yet. The worker usually picks it up within about two minutes.`;
}

const jobNumber = (job) => Number.parseInt(textOf(job?.id).slice(2), 10) || 0;

/** Jobs from the index plus the ones queued in this page; the index wins once it lists a job. */
export function mergeJobs(indexJobs, localJobs = []) {
    const known = new Set();
    const merged = [];
    for (const job of [...list(indexJobs), ...list(localJobs)]) {
        if (!known.has(job.id)) {
            known.add(job.id);
            merged.push(job);
        }
    }

    return merged.sort((a, b) => jobNumber(b) - jobNumber(a));
}

/** The jobs that concern one record, newest first. */
export function jobsForTarget(jobs, targetId) {
    return list(jobs).filter((job) => job.target === targetId).sort((a, b) => jobNumber(b) - jobNumber(a));
}

/** queued, running, done or failed; anything else the worker may one day write is 'unknown'. */
export function jobState(job) {
    return ['queued', 'running', 'done', 'failed'].includes(job?.status) ? job.status : 'unknown';
}

export const isActiveJob = (job) => ACTIVE_JOB_STATES.includes(jobState(job));

/** What the job does, in words. */
export function jobKindLabel(job) {
    if (job?.kind === 'edit') {
        return { set_status: 'Change status', append_note: 'Add a note' }[job.action] ?? 'Edit';
    }

    return {
        apply: 'Accept proposal',
        reject: 'Reject proposal',
        prompt: 'Ask local AI',
        escalate: 'Escalate to remote AI',
        inbox: 'Inbox note',
    }[job?.kind] ?? 'Job';
}

/** The job's state, with the worker's reason when it gave one. */
export function jobStatusLabel(job) {
    const state = jobState(job);
    const reason = textOf(job?.reason).trim();
    if (state === 'failed') {
        return reason === '' ? 'Failed' : `Failed: ${reason}`;
    }
    if (state === 'done') {
        return reason === '' ? 'Done' : `Done (${reason})`;
    }
    if (state === 'unknown') {
        return textOf(job?.status) || 'Unknown';
    }

    return state === 'queued' ? 'Queued' : 'Running';
}

const REQUEST_NAMES = {
    apply: 'Accept',
    reject: 'Reject',
    prompt: 'Question',
    escalate: 'Escalation',
    inbox: 'Inbox note',
};

/** One line for a record's detail, such as "Accept requested (j-0310)". */
export function requestStateText(job) {
    const name = job?.kind === 'edit'
        ? ({ set_status: 'Status change', append_note: 'Note' }[job.action] ?? 'Edit')
        : (REQUEST_NAMES[job?.kind] ?? 'Job');
    const id = textOf(job?.id) === '' ? '' : ` (${job.id})`;
    const state = jobState(job);
    const reason = textOf(job?.reason).trim();
    if (state === 'queued') {
        return `${name} requested${id}`;
    }
    if (state === 'running') {
        return `${name} in progress${id}`;
    }
    if (state === 'done') {
        return `${name} done${reason === '' ? '' : `, ${reason}`}${id}`;
    }
    if (state === 'failed') {
        return `${name} failed${reason === '' ? '' : `: ${reason}`}${id}`;
    }

    return `${name} ${textOf(job?.status) || 'unknown'}${id}`;
}

function jobTime(job, field) {
    const time = Date.parse(textOf(job?.[field]));

    return Number.isNaN(time) ? null : time;
}

/** "5 min ago", or an empty string when the time is unknown. */
export function formatAge(value, now = Date.now()) {
    const time = Date.parse(textOf(value));
    if (Number.isNaN(time)) {
        return '';
    }
    const minutes = Math.floor((now - time) / 60000);
    if (minutes < 1) {
        return 'just now';
    }
    if (minutes < 60) {
        return `${minutes} min ago`;
    }
    if (minutes < 24 * 60) {
        return `${Math.floor(minutes / 60)} h ago`;
    }

    return `${Math.floor(minutes / (24 * 60))} d ago`;
}

/** "created 5 min ago" for a job still queued, "updated 2 h ago" for one that has moved on. */
export function jobAgeText(job, now = Date.now()) {
    const queued = job?.status === 'queued';
    const age = formatAge(queued ? job?.created : (job?.updated || job?.created), now);

    return age === '' ? '' : `${queued ? 'created' : 'updated'} ${age}`;
}

/** A queued job nobody has picked up for a while: the worker may be stuck. */
export function isOverdue(job, now = Date.now(), minutes = QUEUE_OVERDUE_MINUTES) {
    const created = jobTime(job, 'created');

    return job?.status === 'queued' && created !== null && now - created > minutes * 60000;
}

const QUEUE_ORDER = { failed: 0, running: 1, queued: 2, unknown: 3, done: 4 };

/**
 * Jobs the Queue shows: everything not finished, plus finished jobs from the last 14 days.
 * Failed first, then running, queued and done, newest first within each.
 */
export function queueJobs(jobs, now = Date.now(), days = QUEUE_RECENT_DAYS) {
    const cutoff = now - days * DAY_MS;

    return list(jobs)
        .filter((job) => {
            if (jobState(job) !== 'done') {
                return true;
            }
            const finished = jobTime(job, 'updated') ?? jobTime(job, 'created');

            return finished === null || finished >= cutoff;
        })
        .sort((a, b) => QUEUE_ORDER[jobState(a)] - QUEUE_ORDER[jobState(b)] || jobNumber(b) - jobNumber(a));
}

/** "1 failed, 2 queued" in the order that matters most. */
export function queueSummary(jobs) {
    const counts = {};
    for (const job of jobs) {
        counts[jobState(job)] = (counts[jobState(job)] ?? 0) + 1;
    }
    const parts = ['failed', 'running', 'queued', 'unknown', 'done']
        .filter((state) => counts[state] > 0)
        .map((state) => `${counts[state]} ${state === 'unknown' ? 'other' : state}`);

    return parts.length === 0 ? 'No jobs' : parts.join(', ');
}

/** The record a job concerns: its title and id when the index has the title, else the id. */
export function targetLabel(index, targetId) {
    const record = [...list(index?.tasks), ...list(index?.threads), ...list(index?.proposals)]
        .find((item) => item.id === targetId);
    const title = textOf(record?.title);

    return title === '' ? textOf(targetId) : `${title} (${targetId})`;
}

/** A job as the client knows it right after the server accepted the request. */
export function queuedJob(response, request, now = Date.now()) {
    return {
        id: textOf(response?.id),
        kind: textOf(response?.kind) || request.kind,
        target: request.target,
        ...(request.action === undefined ? {} : { action: request.action }),
        status: textOf(response?.status) || 'queued',
        created: new Date(now).toISOString(),
    };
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

/** task, thread or proposal, from the record's type or, failing that, its id. */
export function recordKind(record, id = '') {
    if (Object.hasOwn(TYPE_LABELS, record?.type)) {
        return record.type;
    }
    const source = textOf(record?.id) || id;

    return source.startsWith('th-') ? 'thread' : source.startsWith('t-') ? 'task' : source.startsWith('p-') ? 'proposal' : '';
}

/** "12 of 2,000 characters" for a note or question being typed. */
export function countText(value, limit) {
    return `${[...cleanJobText(value)].length.toLocaleString('en-US')} of ${Number(limit).toLocaleString('en-US')} characters`;
}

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
    // Jobs queued from this page, until the index lists them. Kept in memory only.
    const localJobs = [];
    // The record open in each view's detail, and the views with a request in flight.
    const current = {};
    const busy = new Set();
    let queueTimer = null;
    const filters = {
        'share-tasks': { status: '', tag: '' },
        'share-threads': { status: '', tag: '' },
    };
    let query = '';
    let index = null;

    const panel = (view) => document.getElementById(`${view}-view`);
    const part = (view, name) => panel(view).querySelector(`[data-share-${name}]`);

    function stopQueueRefresh() {
        clearInterval(queueTimer);
        queueTimer = null;
    }

    function showViewError(view, error, { keepList = false } = {}) {
        if (error.status === 401) {
            stopQueueRefresh();
            onError(error);
            return;
        }
        if (!keepList) {
            part(view, 'list').replaceChildren();
            part(view, 'empty').hidden = true;
            part(view, 'summary').textContent = '';
        }
        const message = part(view, 'error');
        message.querySelector('[data-share-error-text]').textContent = error.message
            || 'The share could not be read.';
        message.hidden = false;
    }

    function hideDetail(view) {
        const detail = part(view, 'detail');
        if (detail) {
            detail.hidden = true;
        }
        current[view] = null;
    }

    const allJobs = () => mergeJobs(index?.jobs, localJobs);

    function setActionMessage(view, name, text) {
        const element = part(view, name);
        element.textContent = text;
        element.hidden = text === '';
    }

    function setGroup(view, name, visible) {
        panel(view).querySelector(`[data-share-action-group="${name}"]`).hidden = !visible;
    }

    /** Show the actions that fit the open record, and the jobs already queued for it. */
    function renderActions(view) {
        const root = part(view, 'actions');
        const record = current[view];
        if (!record) {
            root.hidden = true;
            return;
        }

        const jobs = jobsForTarget(allJobs(), record.id);
        const waiting = (matches) => busy.has(view) || jobs.some((job) => isActiveJob(job) && matches(job));
        const statusAction = record.kind === 'task' ? taskStatusAction(record.status) : null;
        const proposal = record.kind === 'proposal' && record.status === 'pending';

        setGroup(view, 'proposal', proposal);
        for (const button of root.querySelectorAll('[data-share-action="apply"], [data-share-action="reject"]')) {
            button.disabled = waiting((job) => job.kind === 'apply' || job.kind === 'reject');
        }
        setGroup(view, 'status', statusAction !== null);
        const statusButton = root.querySelector('[data-share-action="status"]');
        if (statusAction !== null) {
            statusButton.textContent = statusAction.label;
            statusButton.disabled = waiting((job) => job.kind === 'edit' && job.action === 'set_status');
        }
        const noteForm = part(view, 'note-form');
        noteForm.hidden = record.kind === 'proposal';
        noteForm.querySelector('button[type="submit"]').disabled = busy.has(view);
        const promptForm = part(view, 'prompt-form');
        promptForm.hidden = record.kind !== 'thread';
        promptForm.querySelector('button[type="submit"]').disabled = busy.has(view);

        const recent = jobs.slice(0, 5);
        const jobList = part(view, 'record-jobs');
        jobList.replaceChildren(...recent.map((job) => {
            const item = make('li', jobState(job) === 'failed' ? 'share-job is-failed' : 'share-job');
            const age = jobAgeText(job);
            item.textContent = age === '' ? requestStateText(job) : `${requestStateText(job)} · ${age}`;

            return item;
        }));
        jobList.hidden = recent.length === 0;

        root.hidden = record.kind === 'proposal' && !proposal && recent.length === 0;
    }

    function resetActions(view) {
        setActionMessage(view, 'action-status', '');
        setActionMessage(view, 'action-error', '');
        for (const field of panel(view).querySelectorAll('[data-share-note-text], [data-share-prompt-text]')) {
            field.value = '';
        }
        for (const count of panel(view).querySelectorAll('[data-share-count]')) {
            count.textContent = countText('', count.dataset.shareCount);
        }
    }

    /**
     * Send one job request for the open record. The in-flight flag is set before anything is
     * awaited, so a second tap while the first is travelling does nothing.
     */
    async function sendJob(view, build, afterQueued = () => {}) {
        const record = current[view];
        if (!record || busy.has(view)) {
            return;
        }
        setActionMessage(view, 'action-status', '');
        setActionMessage(view, 'action-error', '');
        let request;
        try {
            request = build(record);
        } catch (error) {
            setActionMessage(view, 'action-error', error.message);
            return;
        }

        busy.add(view);
        renderActions(view);
        try {
            const created = await requestApi(SHARE_JOBS_URL, { method: 'POST', body: JSON.stringify(request) });
            const job = queuedJob(created, request);
            localJobs.unshift(job);
            localJobs.length = Math.min(localJobs.length, 50);
            if (current[view]?.id === record.id) {
                afterQueued();
                setActionMessage(view, 'action-status', queuedNotice(request, job.id));
            }
        } catch (error) {
            if (error.status === 401) {
                onError(error);
            } else {
                setActionMessage(view, 'action-error', error.message || 'The request could not be queued. Try again.');
            }
        } finally {
            busy.delete(view);
            renderActions(view);
        }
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
        current[view] = { id: textOf(record.id) || id, kind: recordKind(record, id), status: textOf(record.status) };
        resetActions(view);
        renderActions(view);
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

    function renderQueueItem(job, now) {
        const state = jobState(job);
        const item = make('li', state === 'failed' ? 'record-item is-failed' : 'record-item');
        const heading = make('div', 'record-heading');
        heading.append(make('h3', '', jobKindLabel(job)), make('span', `job-state is-${state}`, jobStatusLabel(job)));
        item.append(heading, make('p', 'record-description', [targetLabel(index, job.target), job.id].filter(Boolean).join(' · ')));
        const notes = [jobAgeText(job, now)];
        if (isOverdue(job, now)) {
            notes.push('still waiting; the worker may not be running');
        }
        const line = notes.filter(Boolean).join(' · ');
        if (line !== '') {
            item.append(make('p', 'record-description', line));
        }

        return item;
    }

    function renderQueue(view) {
        const now = Date.now();
        const jobs = queueJobs(allJobs(), now);
        part(view, 'error').hidden = true;
        const summary = part(view, 'summary');
        const text = queueSummary(jobs);
        if (summary.textContent !== text) {
            summary.textContent = text;
        }
        const empty = part(view, 'empty');
        empty.textContent = 'No jobs are queued, running or recently finished.';
        empty.hidden = jobs.length > 0;
        part(view, 'list').replaceChildren(...jobs.map((job) => renderQueueItem(job, now)));
        part(view, 'refreshed').textContent = `Checked ${new Date(now).toLocaleTimeString()}`;
    }

    function render(view) {
        problemCount(view);
        if (view === 'share-queue') {
            renderQueue(view);
        } else if (view === 'share-tasks') {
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

    async function load(view, { quiet = false } = {}) {
        const token = (requests.index += 1);
        let data;
        try {
            data = await requestApi(SHARE_INDEX_URL);
        } catch (error) {
            if (token === requests.index) {
                showViewError(view, error, { keepList: quiet });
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

    /** Poll the index while the Queue is on screen; the timer ends itself once it is not. */
    function startQueueRefresh() {
        if (queueTimer !== null) {
            return;
        }
        queueTimer = setInterval(() => {
            if (panel('share-queue').closest('[hidden]') !== null) {
                stopQueueRefresh();
            } else if (!document.hidden) {
                void load('share-queue', { quiet: true });
            }
        }, QUEUE_REFRESH_MS);
    }

    function runAction(view, name) {
        if (name === 'apply') {
            void sendJob(view, (record) => applyRequest(record.id));
        } else if (name === 'reject') {
            void sendJob(view, (record) => rejectRequest(record.id));
        } else if (name === 'status') {
            void sendJob(view, (record) => {
                const next = taskStatusAction(record.status);
                if (next === null) {
                    throw new Error('This task has no status to change.');
                }

                return statusRequest(record.id, record.status, next.to);
            });
        }
    }

    function bind() {
        for (const view of SHARE_VIEWS) {
            const root = panel(view);
            root.addEventListener('click', (event) => {
                const target = event.target.closest('[data-share-open]');
                const action = event.target.closest('[data-share-action]');
                if (target) {
                    void openRecord(view, target.dataset.shareOpen);
                } else if (action) {
                    runAction(view, action.dataset.shareAction);
                } else if (event.target.closest('[data-share-retry], [data-share-refresh]')) {
                    void load(view);
                } else if (event.target.closest('[data-share-close]')) {
                    hideDetail(view);
                }
            });
            root.addEventListener('input', (event) => {
                const form = event.target.closest('[data-share-note-form], [data-share-prompt-form]');
                if (form) {
                    const count = form.querySelector('[data-share-count]');
                    count.textContent = countText(event.target.value, count.dataset.shareCount);
                }
            });
            root.addEventListener('submit', (event) => {
                const form = event.target.closest('[data-share-note-form], [data-share-prompt-form]');
                if (!form) {
                    return;
                }
                event.preventDefault();
                const field = form.querySelector('textarea');
                const note = form.matches('[data-share-note-form]');
                void sendJob(
                    view,
                    (record) => (note ? noteRequest(record.id, field.value) : promptRequest(record.id, field.value)),
                    () => {
                        field.value = '';
                        const count = form.querySelector('[data-share-count]');
                        count.textContent = countText('', count.dataset.shareCount);
                    },
                );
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

    const loaders = Object.fromEntries(SHARE_VIEWS.map((view) => [view, () => load(view)]));
    loaders['share-queue'] = async () => {
        await load('share-queue');
        startQueueRefresh();
    };

    return { bind, loaders };
}

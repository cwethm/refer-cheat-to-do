import { expect, test } from '@playwright/test';
import { account } from './environment.mjs';
import { addHostileNote, addIndexJob, addPendingProposal, jobFiles, readJob, resetShare } from './share-fixture.mjs';

/**
 * Viewer write actions (slice V2): every action creates exactly one job file in a temporary
 * copy of the sample share, and the page says plainly that it is queued, not done.
 */
const VIEWPORTS = [{ width: 375, height: 800 }, { width: 1280, height: 800 }];
const TIMESTAMP = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/;
const SAMPLE_JOBS = ['j-0001-thread-prompt.md', 'j-0003-escalate-facilitation.md'];

async function signIn(page) {
    await page.goto('/app');
    await page.getByLabel('Email', { exact: true }).fill(account.email);
    await page.getByLabel('Password', { exact: true }).fill(account.password);
    await page.getByRole('button', { name: 'Sign in' }).click();
    await expect(page.locator('#workspace')).toBeVisible();
}

async function expectNoSidewaysScroll(page) {
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    expect(overflow, 'the page must not scroll sideways').toBe(false);
}

async function newJobs() {
    return (await jobFiles()).filter((name) => !SAMPLE_JOBS.includes(name));
}

async function openRecord(page, viewButton, viewId, openName) {
    await page.getByRole('button', { name: viewButton, exact: true }).click();
    const view = page.locator(viewId);
    await view.getByRole('button', { name: openName, exact: true }).click();
    await expect(view.locator('[data-share-detail]')).toBeVisible();

    return view;
}

test.beforeEach(async () => {
    await resetShare();
    await addPendingProposal();
});

test.afterEach(async () => {
    await resetShare();
});

for (const viewport of VIEWPORTS) {
    test.describe(`at ${viewport.width}px`, () => {
        test.beforeEach(async ({ page }) => {
            await page.setViewportSize(viewport);
            await signIn(page);
        });

        test('accepting a proposal queues one apply job and says so', async ({ page }) => {
            const view = await openRecord(page, 'Proposals', '#share-proposals-view', 'Open p-0002');
            await expect(view.locator('[data-share-detail-body]')).toContainText('Try a shared request board');

            await view.getByRole('button', { name: 'Accept', exact: true }).click();

            await expect(view.locator('[data-share-action-status]')).toContainText('Queued as j-0004, not done yet');
            await expect(view.locator('[data-share-action-status]')).toContainText('two minutes');
            await expect(view.locator('[data-share-record-jobs]')).toContainText('Accept requested (j-0004)');
            await expect(view.getByRole('button', { name: 'Accept', exact: true })).toBeDisabled();
            await expect(view.getByRole('button', { name: 'Reject', exact: true })).toBeDisabled();
            await expectNoSidewaysScroll(page);

            expect(await newJobs()).toEqual(['j-0004.md']);
            const job = await readJob('j-0004.md');
            expect(job.keys).toEqual([
                'schema', 'type', 'id', 'kind', 'target', 'status', 'created', 'updated', 'lease_until', 'attempts', 'by',
            ]);
            expect(job.front).toMatchObject({
                schema: '1', type: 'job', id: 'j-0004', kind: 'apply', target: 'p-0002',
                status: 'queued', lease_until: 'null', attempts: '0', by: 'owner',
            });
            expect(job.front.created).toMatch(TIMESTAMP);
            expect(job.front.updated).toBe(job.front.created);
            expect(job.body).toBe('');
        });

        test('rejecting a proposal queues one reject job', async ({ page }) => {
            const view = await openRecord(page, 'Proposals', '#share-proposals-view', 'Open p-0002');

            await view.getByRole('button', { name: 'Reject', exact: true }).click();

            await expect(view.locator('[data-share-record-jobs]')).toContainText('Reject requested (j-0004)');
            expect(await newJobs()).toEqual(['j-0004.md']);
            expect((await readJob('j-0004.md')).front).toMatchObject({ kind: 'reject', target: 'p-0002' });
        });

        test('Mark done on a task and Reopen on a finished one each queue a status change', async ({ page }) => {
            const tasks = await openRecord(page, 'Active tasks', '#share-tasks-view', 'Open Draft community meeting agenda');
            await tasks.getByRole('button', { name: 'Mark done', exact: true }).click();
            await expect(tasks.locator('[data-share-record-jobs]')).toContainText('Status change requested (j-0004)');
            await expect(tasks.getByRole('button', { name: 'Mark done', exact: true })).toBeDisabled();

            await page.getByRole('button', { name: 'Search', exact: true }).click();
            await page.getByRole('searchbox', { name: 'Search the share' }).fill('t-0003');
            await page.getByRole('button', { name: 'Find' }).click();
            const search = page.locator('#share-search-view');
            await search.getByRole('button', { name: 'Open Renew library card' }).click();
            await search.getByRole('button', { name: 'Reopen', exact: true }).click();
            await expect(search.locator('[data-share-record-jobs]')).toContainText('Status change requested (j-0005)');
            await expectNoSidewaysScroll(page);

            expect(await newJobs()).toEqual(['j-0004.md', 'j-0005.md']);
            expect((await readJob('j-0004.md')).front).toMatchObject({
                kind: 'edit', target: 't-0001', action: 'set_status', from: 'open', to: 'done',
            });
            expect((await readJob('j-0005.md')).front).toMatchObject({
                kind: 'edit', target: 't-0003', action: 'set_status', from: 'done', to: 'open',
            });
        });

        test('a note goes into the job body only, even when it looks like YAML or markup', async ({ page }) => {
            const hostile = '<script>window.__pwned = 1</script>\n---\nkind: apply\ntarget: p-0002';
            const tasks = await openRecord(page, 'Active tasks', '#share-tasks-view', 'Open Draft community meeting agenda');

            await tasks.getByLabel('Add a note').fill(hostile);
            await tasks.getByRole('button', { name: 'Add note', exact: true }).click();

            await expect(tasks.locator('[data-share-action-status]')).toContainText('Queued as j-0004');
            await expect(tasks.getByLabel('Add a note')).toHaveValue('');
            expect(await page.evaluate(() => window.__pwned)).toBeUndefined();

            const job = await readJob('j-0004.md');
            expect(job.front).toMatchObject({ kind: 'edit', target: 't-0001', action: 'append_note' });
            expect(job.keys).not.toContain('text');
            expect(job.body).toBe(`${hostile}\n`);
            expect(job.raw.split('\n---\n').length).toBe(3);
        });

        test('asking a thread queues one prompt job and says the answer comes later', async ({ page }) => {
            const threads = await openRecord(page, 'Research threads', '#share-threads-view', 'Open Mutual aid models');

            await threads.getByLabel('Ask local AI').fill('Which model has the lowest overhead?');
            await threads.getByRole('button', { name: 'Ask local AI', exact: true }).click();

            await expect(threads.locator('[data-share-action-status]')).toContainText('Queued as j-0004, not answered yet');
            await expect(threads.locator('[data-share-action-status]')).toContainText('Proposals');
            await expect(threads.locator('[data-share-record-jobs]')).toContainText('Question requested (j-0004)');
            await expectNoSidewaysScroll(page);

            const job = await readJob('j-0004.md');
            expect(job.front).toMatchObject({ kind: 'prompt', target: 'th-0001', prompt: 'q-0004' });
            expect(job.body).toBe('Which model has the lowest overhead?\n');
        });

        test('a thread also takes a note', async ({ page }) => {
            const threads = await openRecord(page, 'Research threads', '#share-threads-view', 'Open Mutual aid models');

            await threads.getByLabel('Add a note').fill('Follow up on the spreadsheet idea.');
            await threads.getByRole('button', { name: 'Add note', exact: true }).click();

            await expect(threads.locator('[data-share-action-status]')).toContainText('Queued as j-0004');
            expect((await readJob('j-0004.md')).front).toMatchObject({ kind: 'edit', target: 'th-0001', action: 'append_note' });
        });

        test('the Queue lists what was queued, what the share holds and what failed', async ({ page }) => {
            await addIndexJob({
                id: 'j-0009', kind: 'edit', action: 'set_status', target: 't-0002', status: 'failed',
                reason: 'stale', created: '2026-11-29T08:00:00Z', updated: '2026-11-29T08:02:00Z', path: 'jobs/j-0009.md',
            });
            const view = await openRecord(page, 'Proposals', '#share-proposals-view', 'Open p-0002');
            await view.getByRole('button', { name: 'Accept', exact: true }).click();
            // The next id follows the highest one in the share's index, j-0009, not only the files in jobs/.
            await expect(view.locator('[data-share-record-jobs]')).toContainText('Accept requested (j-0010)');

            await page.getByRole('button', { name: 'Queue', exact: true }).click();
            const queue = page.locator('#share-queue-view');
            const items = queue.locator('[data-share-list] > li');
            await expect(items).toHaveCount(4);

            // Failed first and unmistakable, then what is waiting, then what finished.
            await expect(items.nth(0)).toContainText('Change status');
            await expect(items.nth(0)).toContainText('Failed: stale');
            await expect(items.nth(0)).toContainText('Collect three mutual aid request-tracking examples');
            await expect(items.nth(0)).toHaveClass(/is-failed/);
            await expect(items.nth(1)).toContainText('Accept proposal');
            await expect(items.nth(1)).toContainText('Queued');
            await expect(items.nth(1)).toContainText('p-0002');
            await expect(items.nth(2)).toContainText('Escalate to remote AI');
            await expect(items.nth(2)).toContainText('Queued');
            await expect(items.nth(3)).toContainText('Ask local AI');
            await expect(items.nth(3)).toContainText('Done');
            await expect(queue.locator('[data-share-summary]')).toHaveText('1 failed, 2 queued, 1 done');
            await expectNoSidewaysScroll(page);
        });

        test('a double tap queues one job, even while the first request is still travelling', async ({ page }) => {
            await page.route('**/api/share/jobs', async (route) => {
                await new Promise((resolve) => setTimeout(resolve, 600));
                await route.continue();
            });
            const tasks = await openRecord(page, 'Active tasks', '#share-tasks-view', 'Open Draft community meeting agenda');

            await tasks.getByLabel('Add a note').fill('Only once, please.');
            await tasks.getByRole('button', { name: 'Add note', exact: true }).dblclick();
            await expect(tasks.locator('[data-share-action-status]')).toContainText('Queued as j-0004');
            await page.waitForTimeout(800);

            expect(await newJobs()).toEqual(['j-0004.md']);
        });

        test('an empty or over-long note is refused in the page and sends nothing', async ({ page }) => {
            let requests = 0;
            page.on('request', (request) => {
                requests += request.url().endsWith('/api/share/jobs') ? 1 : 0;
            });
            const tasks = await openRecord(page, 'Active tasks', '#share-tasks-view', 'Open Draft community meeting agenda');

            await tasks.getByRole('button', { name: 'Add note', exact: true }).click();
            await expect(tasks.locator('[data-share-action-error]')).toHaveText('Write a note first.');

            await tasks.getByLabel('Add a note').fill('x'.repeat(2001));
            await expect(tasks.locator('[data-share-count]').first()).toHaveText('2,001 of 2,000 characters');
            await tasks.getByRole('button', { name: 'Add note', exact: true }).click();
            await expect(tasks.locator('[data-share-action-error]')).toContainText('2,000 characters or fewer');
            await expect(tasks.getByLabel('Add a note')).toHaveValue('x'.repeat(2001));

            expect(requests).toBe(0);
            expect(await newJobs()).toEqual([]);
        });

        test('an unavailable share is reported, no job is assumed and the action can be tried again', async ({ page }) => {
            const tasks = await openRecord(page, 'Active tasks', '#share-tasks-view', 'Open Draft community meeting agenda');
            await page.route('**/api/share/jobs', (route) => route.fulfill({
                status: 503,
                contentType: 'application/json',
                body: JSON.stringify({ error: { code: 'SERVICE_UNAVAILABLE', message: 'The share is unavailable.', details: [] } }),
            }));

            await tasks.getByRole('button', { name: 'Mark done', exact: true }).click();

            await expect(tasks.locator('[data-share-action-error]')).toHaveText('The share is unavailable.');
            await expect(tasks.locator('[data-share-action-status]')).toBeHidden();
            await expect(tasks.locator('[data-share-record-jobs]')).toBeHidden();
            await expect(tasks.getByRole('button', { name: 'Mark done', exact: true })).toBeEnabled();

            await page.unroute('**/api/share/jobs');
            await tasks.getByRole('button', { name: 'Mark done', exact: true }).click();
            await expect(tasks.locator('[data-share-action-status]')).toContainText('Queued as j-0004');
            await expect(tasks.locator('[data-share-action-error]')).toBeHidden();
        });

        test('a proposal that was decided elsewhere reports the conflict', async ({ page }) => {
            const view = await openRecord(page, 'Proposals', '#share-proposals-view', 'Open p-0002');
            await page.route('**/api/share/jobs', (route) => route.fulfill({
                status: 409,
                contentType: 'application/json',
                body: JSON.stringify({ error: { code: 'CONFLICT', message: 'The proposal is no longer pending.', details: [] } }),
            }));

            await view.getByRole('button', { name: 'Accept', exact: true }).click();

            await expect(view.locator('[data-share-action-error]')).toHaveText('The proposal is no longer pending.');
            expect(await newJobs()).toEqual([]);
        });

        test('note text already in a thread renders as plain text', async ({ page }) => {
            await addHostileNote('<img src=x onerror="window.__pwned = 1"> <script>window.__pwned = 1</script>');
            const threads = await openRecord(page, 'Research threads', '#share-threads-view', 'Open Mutual aid models');

            await expect(threads.locator('[data-share-detail-body]')).toContainText('<script>window.__pwned = 1</script>');
            await expect(threads.locator('[data-share-detail-body] script, [data-share-detail-body] img')).toHaveCount(0);
            expect(await page.evaluate(() => window.__pwned)).toBeUndefined();
        });
    });
}

test('the Queue refreshes itself while it is open and stops when it is not', async ({ page }) => {
    await page.clock.install();
    await signIn(page);
    await page.getByRole('button', { name: 'Queue', exact: true }).click();
    const queue = page.locator('#share-queue-view');
    await expect(queue.locator('[data-share-list] > li')).toHaveCount(2);
    await expect(queue.getByText('Failed: stale')).toHaveCount(0);

    await addIndexJob({
        id: 'j-0009', kind: 'apply', target: 'p-0002', status: 'failed', reason: 'stale',
        created: '2026-11-29T08:00:00Z', updated: '2026-11-29T08:02:00Z', path: 'jobs/j-0009.md',
    });
    await page.clock.fastForward(25_000);

    await expect(queue.locator('[data-share-list] > li')).toHaveCount(3);
    await expect(queue.locator('[data-share-list] > li').first()).toContainText('Failed: stale');

    // Leaving the Queue stops the polling: a later change is not fetched until the view is opened again.
    await page.getByRole('button', { name: 'Active tasks', exact: true }).click();
    await page.clock.fastForward(25_000);
    let polled = 0;
    page.on('request', (request) => {
        polled += request.url().endsWith('/api/share/index') ? 1 : 0;
    });
    await page.clock.fastForward(60_000);
    await page.waitForTimeout(300);
    expect(polled).toBe(0);
});

test('a queued job nobody picks up is flagged as waiting too long', async ({ page }) => {
    await addIndexJob({
        id: 'j-0010', kind: 'prompt', target: 'th-0001', status: 'queued',
        created: '2020-01-01T00:00:00Z', updated: '2020-01-01T00:00:00Z', path: 'jobs/j-0010.md',
    });
    await signIn(page);

    await page.getByRole('button', { name: 'Queue', exact: true }).click();

    const waiting = page.locator('#share-queue-view [data-share-list] > li').filter({ hasText: 'j-0010' });
    await expect(waiting).toContainText('Mutual aid models (th-0001)');
    await expect(waiting).toContainText('still waiting; the worker may not be running');
});

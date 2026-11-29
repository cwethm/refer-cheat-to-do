import { expect, test } from '@playwright/test';
import { account } from './environment.mjs';
import { resetShare } from './share-fixture.mjs';

/**
 * Read-only share views, served from a throwaway copy of samples/RCT-test through the local share source.
 */
test.beforeEach(async () => {
    await resetShare();
});

async function signIn(page) {
    await page.goto('/app');
    await page.getByLabel('Email', { exact: true }).fill(account.email);
    await page.getByLabel('Password', { exact: true }).fill(account.password);
    await page.getByRole('button', { name: 'Sign in' }).click();
    await expect(page.locator('#workspace')).toBeVisible();
}

for (const viewport of [{ width: 375, height: 800 }, { width: 1280, height: 800 }]) {
    test(`share views render at ${viewport.width}px`, async ({ page }) => {
        await page.setViewportSize(viewport);
        await signIn(page);

        await page.getByRole('button', { name: 'Active tasks' }).click();
        const tasks = page.locator('#share-tasks-view');
        await expect(tasks.getByText('Draft community meeting agenda')).toBeVisible();
        await expect(tasks.getByText('Renew library card')).toHaveCount(0);

        await page.getByRole('button', { name: 'Research threads' }).click();
        const threads = page.locator('#share-threads-view');
        await threads.getByRole('button', { name: 'Open Mutual aid models' }).click();
        await expect(threads.locator('[data-share-detail]')).toBeVisible();
        await expect(threads.locator('[data-share-detail-body]')).toContainText('mutual aid');

        const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
        expect(overflow, 'the page must not scroll sideways').toBe(false);

        await page.getByRole('button', { name: 'Search', exact: true }).click();
        await page.getByRole('searchbox', { name: 'Search the share' }).fill('outreach');
        await page.getByRole('button', { name: 'Find' }).click();
        await expect(page.locator('#share-search-view').getByText('Draft community meeting agenda')).toBeVisible();

        await page.getByRole('button', { name: 'Proposals' }).click();
        await expect(page.locator('#share-proposals-view [data-share-summary]')).not.toBeEmpty();
    });
}

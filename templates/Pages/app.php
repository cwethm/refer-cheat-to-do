<?php
declare(strict_types=1);

/**
 * @var \App\View\AppView $this
 */
$this->disableAutoLayout();
?>
<!doctype html>
<html lang="en">
<head>
    <?= $this->Html->charset() ?>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="theme-color" content="#f7f7f2">
    <meta name="csrf-token" content="<?= h((string)$this->getRequest()->getAttribute('csrfToken', '')) ?>">
    <title>Cheat to do</title>
    <?= $this->Html->css('/css/app.css?v=' . filemtime(WWW_ROOT . 'css/app.css')) ?>
    <?= $this->Html->script('/js/app.mjs?v=' . filemtime(WWW_ROOT . 'js/app.mjs'), ['type' => 'module']) ?>
</head>
<body>
    <a class="skip-link" href="#main-content">Skip to content</a>
    <header class="site-header">
        <a class="brand" href="/app" aria-label="Cheat to do home">cheat<span>to</span>do</a>
        <div id="account-actions" class="account-actions" hidden>
            <span id="account-email" class="account-email"></span>
            <a id="export-link" class="button button-quiet" href="/api/export" download>Export my data</a>
            <button id="logout-button" class="button button-quiet" type="button">Sign out</button>
        </div>
    </header>
    <main id="main-content" class="page-shell">
        <p id="notice" class="notice" role="status" aria-live="polite">Checking your session…</p>
        <section id="login-panel" class="login-panel" aria-labelledby="login-title" hidden>
            <div class="eyebrow">A little more headspace</div>
            <h1 id="login-title">Pick up where you left off.</h1>
            <p class="intro">Sign in to capture, organize, and review what matters.</p>
            <form id="login-form" class="form-stack">
                <label for="login-email">Email</label>
                <input id="login-email" name="email" type="email" autocomplete="username" required>
                <label for="login-password">Password</label>
                <input id="login-password" name="password" type="password" autocomplete="current-password" required>
                <button class="button button-primary" type="submit">Sign in</button>
            </form>
            <p class="login-aside"><button id="forgot-password-button" class="text-button" type="button">Forgot your password?</button></p>
        </section>
        <section id="reset-request-panel" class="login-panel" aria-labelledby="reset-request-title" hidden>
            <div class="eyebrow">Locked out?</div>
            <h1 id="reset-request-title">Reset your password.</h1>
            <p class="intro">Enter the address you sign in with. If it has an account, we will email it a link that sets a new password. The link works once and expires within the hour.</p>
            <form id="reset-request-form" class="form-stack">
                <label for="reset-request-email">Email address</label>
                <input id="reset-request-email" name="email" type="email" autocomplete="username" maxlength="191" required>
                <button class="button button-primary" type="submit">Email me a reset link</button>
            </form>
            <p class="login-aside"><button class="text-button" type="button" data-account-back>Back to sign in</button></p>
        </section>
        <section id="account-link-panel" class="login-panel" aria-labelledby="account-link-title" hidden>
            <div class="eyebrow">Almost there</div>
            <h1 id="account-link-title">Choose a password.</h1>
            <p id="account-link-intro" class="intro"></p>
            <form id="account-link-form" class="form-stack" novalidate>
                <label for="account-link-password">New password</label>
                <input id="account-link-password" name="password" type="password" autocomplete="new-password" minlength="8" maxlength="255" required aria-describedby="account-link-hint">
                <label for="account-link-confirm">Repeat the new password</label>
                <input id="account-link-confirm" name="confirm" type="password" autocomplete="new-password" minlength="8" maxlength="255" required>
                <p id="account-link-hint" class="result-summary">Use at least 8 characters.</p>
                <button id="account-link-submit" class="button button-primary" type="submit">Save password</button>
            </form>
            <p class="login-aside"><button class="text-button" type="button" data-account-back>Back to sign in</button></p>
        </section>
        <section id="workspace" hidden>
            <div class="welcome-row">
                <div>
                    <div class="eyebrow">Your workspace</div>
                    <h1>Make room for what matters.</h1>
                </div>
                <nav class="view-nav" aria-label="Workspace views">
                    <button class="view-button is-current" type="button" data-view="share-tasks" aria-pressed="true">Active tasks</button>
                    <button class="view-button" type="button" data-view="share-threads" aria-pressed="false">Research threads</button>
                    <button class="view-button" type="button" data-view="share-search" aria-pressed="false">Search</button>
                    <button class="view-button" type="button" data-view="share-proposals" aria-pressed="false">Proposals</button>
                    <button class="view-button" type="button" data-view="share-queue" aria-pressed="false">Queue</button>
                    <button class="view-button" type="button" data-view="account" aria-pressed="false">Account</button>
                </nav>
            </div>
            <?php
            $shareViews = [
                'share-tasks' => ['Active tasks', 'Open and in-progress tasks from the share.', ['', 'open', 'doing']],
                'share-threads' => ['Research threads', 'Active and parked threads from the share.', ['', 'active', 'parked']],
                'share-search' => ['Search', 'Find a task, thread or proposal by title, tag or id.', null],
                'share-proposals' => ['Proposals', 'Machine-made changes waiting for your review. Accept or reject queues a job; the worker applies it within about two minutes.', null],
                'share-queue' => ['Queue', 'Jobs waiting for the worker, running, failed, or finished in the last 14 days. This list refreshes itself while it is open.', null],
            ];
            foreach ($shareViews as $key => [$label, $hint, $statuses]) :
                ?>
            <section id="<?= h($key) ?>-view" class="view-panel" aria-labelledby="<?= h($key) ?>-title" hidden>
                <div class="surface">
                    <div class="section-heading"><div><div class="eyebrow">From the share</div><h2 id="<?= h($key) ?>-title"><?= h($label) ?></h2></div></div>
                    <p class="result-summary"><?= h($hint) ?></p>
                    <?php if ($key === 'share-search') : ?>
                    <form id="share-search-form" class="form-stack" role="search">
                        <label for="share-search-input">Search the share</label>
                        <input id="share-search-input" type="search" maxlength="100" autocomplete="off">
                        <button class="button button-primary" type="submit">Find</button>
                    </form>
                    <?php elseif ($key === 'share-queue') : ?>
                    <div class="filter-row">
                        <button class="button button-quiet" type="button" data-share-refresh>Refresh</button>
                        <span class="result-summary" data-share-refreshed></span>
                    </div>
                    <?php elseif ($statuses !== null) : ?>
                    <div class="filter-row">
                        <label for="<?= h($key) ?>-status">Status</label>
                        <select id="<?= h($key) ?>-status" data-share-filter="status">
                            <?php foreach ($statuses as $status) : ?>
                            <option value="<?= h($status) ?>"><?= h($status === '' ? 'Active' : $status) ?></option>
                            <?php endforeach; ?>
                        </select>
                        <label for="<?= h($key) ?>-tag">Tag</label>
                        <select id="<?= h($key) ?>-tag" data-share-filter="tag"><option value="">All tags</option></select>
                    </div>
                    <?php endif; ?>
                    <p class="result-summary" data-share-summary role="status" aria-live="polite"></p>
                    <p class="result-summary" data-share-problems hidden></p>
                    <div class="notice is-error" data-share-error hidden>
                        <span data-share-error-text></span>
                        <button class="button button-quiet" type="button" data-share-retry>Retry</button>
                    </div>
                    <ul class="record-list" data-share-list></ul>
                    <p class="empty-copy" data-share-empty hidden></p>
                </div>
                <?php if ($key !== 'share-queue') : ?>
                <section class="surface share-detail" data-share-detail aria-label="Record detail" hidden>
                    <div class="section-heading">
                        <div>
                            <div class="eyebrow" data-share-detail-meta></div>
                            <h3 data-share-detail-title tabindex="-1"></h3>
                        </div>
                        <button class="button button-quiet" type="button" data-share-close>Close</button>
                    </div>
                    <p class="notice" data-share-detail-stale hidden>This file changed after it was indexed, so it may be out of date.</p>
                    <ul class="tag-list" data-share-detail-tags></ul>
                    <ul class="tag-list" data-share-detail-links aria-label="Linked records"></ul>
                    <div class="share-body" data-share-detail-body></div>
                    <section class="share-actions" data-share-actions aria-labelledby="<?= h($key) ?>-actions-title" hidden>
                        <h4 id="<?= h($key) ?>-actions-title">Actions</h4>
                        <p class="result-summary">An action is queued for the worker, not done at once. It usually takes about two minutes.</p>
                        <div class="share-action-row" data-share-action-group="proposal" hidden>
                            <button class="button button-primary" type="button" data-share-action="apply">Accept</button>
                            <button class="button button-danger" type="button" data-share-action="reject">Reject</button>
                        </div>
                        <div class="share-action-row" data-share-action-group="status" hidden>
                            <button class="button button-secondary" type="button" data-share-action="status">Mark done</button>
                        </div>
                        <form class="form-stack" data-share-note-form novalidate hidden>
                            <label for="<?= h($key) ?>-note-text">Add a note</label>
                            <textarea id="<?= h($key) ?>-note-text" rows="3" data-share-note-text aria-describedby="<?= h($key) ?>-note-count"></textarea>
                            <p class="result-summary" id="<?= h($key) ?>-note-count" data-share-count="2000">0 of 2,000 characters</p>
                            <div><button class="button button-secondary" type="submit">Add note</button></div>
                        </form>
                        <form class="form-stack" data-share-prompt-form novalidate hidden>
                            <label for="<?= h($key) ?>-prompt-text">Ask local AI</label>
                            <textarea id="<?= h($key) ?>-prompt-text" rows="3" data-share-prompt-text aria-describedby="<?= h($key) ?>-prompt-hint <?= h($key) ?>-prompt-count"></textarea>
                            <p class="result-summary" id="<?= h($key) ?>-prompt-hint">The answer comes back later as a pending proposal under Proposals, usually within a few minutes.</p>
                            <p class="result-summary" id="<?= h($key) ?>-prompt-count" data-share-count="4000">0 of 4,000 characters</p>
                            <div><button class="button button-secondary" type="submit">Ask local AI</button></div>
                        </form>
                        <p class="notice" data-share-action-status role="status" aria-live="polite" hidden></p>
                        <p class="notice is-error" data-share-action-error role="alert" hidden></p>
                        <ul class="share-job-list" data-share-record-jobs aria-label="Jobs for this record" hidden></ul>
                    </section>
                </section>
                <?php endif; ?>
            </section>
            <?php endforeach; ?>
            <section id="account-view" class="view-panel" aria-labelledby="account-title" hidden>
                <div class="section-heading">
                    <div><div class="eyebrow">Keep it yours</div><h2 id="account-title">Account</h2></div>
                </div>
                <p class="intro">Changing your password signs out every other browser where you are signed in.</p>
                <section class="surface account-surface" aria-labelledby="password-change-title">
                    <h3 id="password-change-title" class="panel-title">Change your password</h3>
                    <form id="password-change-form" class="form-stack" novalidate>
                        <label for="current-password">Current password</label>
                        <input id="current-password" name="current_password" type="password" autocomplete="current-password" maxlength="255" required>
                        <label for="new-password">New password</label>
                        <input id="new-password" name="new_password" type="password" autocomplete="new-password" minlength="8" maxlength="255" required aria-describedby="new-password-hint">
                        <label for="new-password-confirm">Repeat the new password</label>
                        <input id="new-password-confirm" name="confirm" type="password" autocomplete="new-password" minlength="8" maxlength="255" required>
                        <p id="new-password-hint" class="result-summary">Use at least 8 characters, different from the current password.</p>
                        <button class="button button-primary" type="submit">Change password</button>
                    </form>
                </section>
                <section class="surface account-surface" aria-labelledby="invitation-title">
                    <h3 id="invitation-title" class="panel-title">Invite someone</h3>
                    <p class="result-summary">We email them a link to create their own account. The link works once and expires after a week. Nothing you own is shared with them.</p>
                    <form id="invitation-form" class="form-stack">
                        <label for="invitation-email">Their email address</label>
                        <input id="invitation-email" name="email" type="email" autocomplete="off" maxlength="191" required>
                        <button class="button button-secondary" type="submit">Send invitation</button>
                    </form>
                </section>
            </section>
        </section>
    </main>
</body>
</html>

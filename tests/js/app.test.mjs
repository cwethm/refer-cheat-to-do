import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import {
    getErrorMessage,
    isValidId,
    newPasswordProblem,
    parseAccountLink,
    PASSWORD_MAX_LENGTH,
    PASSWORD_MIN_LENGTH,
    requestApi,
    setText,
} from '../../webroot/js/app.mjs';

test('API errors use the established message or a status fallback', () => {
    assert.equal(getErrorMessage({ error: { message: 'Not allowed.' } }, 403), 'Not allowed.');
    assert.equal(
        getErrorMessage({ data: { message: 'not an error' } }, 503),
        'The request could not be completed (503).',
    );
});

test('resource IDs reject malformed and unsafe values', () => {
    for (const id of [1, '2', Number.MAX_SAFE_INTEGER]) {
        assert.equal(isValidId(id), true);
    }
    for (const id of [0, -1, true, ' 2', '1 OR 1=1', '9007199254740992', null, undefined]) {
        assert.equal(isValidId(id), false);
    }
});

test('user-provided text is assigned as text, never parsed as markup', () => {
    const element = { textContent: '' };
    const hostile = '<img src=x onerror=alert(1)>';
    setText(element, hostile);

    assert.equal(element.textContent, hostile);
});

test('API client sends the CSRF token and uses same-origin session requests', async () => {
    const originalFetch = globalThis.fetch;
    const originalDocument = globalThis.document;
    let captured;
    globalThis.document = {
        querySelector: (selector) => (selector === 'meta[name="csrf-token"]' ? { content: 'csrf-token' } : null),
    };
    globalThis.fetch = async (path, options) => {
        captured = { path, options };
        return {
            ok: true,
            json: async () => ({ data: { saved: true }, meta: { pagination: { total: 1 } } }),
        };
    };
    try {
        assert.deepEqual(await requestApi('/api/reference-cards', {
            method: 'POST',
            body: JSON.stringify({ title: 'Write tests' }),
        }), { saved: true, meta: { pagination: { total: 1 } } });
        assert.equal(captured.path, '/api/reference-cards');
        assert.equal(captured.options.credentials, 'same-origin');
        assert.equal(captured.options.headers.Accept, 'application/json');
        assert.equal(captured.options.headers['Content-Type'], 'application/json');
        assert.equal(captured.options.headers['X-CSRF-Token'], 'csrf-token');
    } finally {
        globalThis.fetch = originalFetch;
        if (originalDocument === undefined) {
            delete globalThis.document;
        } else {
            globalThis.document = originalDocument;
        }
    }
});

test('API client propagates safe API errors and their status', async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async () => ({
        ok: false,
        status: 401,
        json: async () => ({ error: { message: 'Authentication is required.' } }),
    });
    try {
        await assert.rejects(
            requestApi('/api/auth/me'),
            (error) => error.status === 401 && error.message === 'Authentication is required.',
        );
    } finally {
        globalThis.fetch = originalFetch;
    }
});

test('client has no unsafe HTML sinks or persistent credential storage', async () => {
    const source = await readFile(new URL('../../webroot/js/app.mjs', import.meta.url), 'utf8');

    assert.doesNotMatch(source, /\.innerHTML|\.outerHTML|insertAdjacentHTML/);
    assert.doesNotMatch(source, /localStorage|sessionStorage/);
    assert.match(source, /credentials:\s*'same-origin'/);
});

test('an unreadable error body still produces a readable message', async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async () => ({
        ok: false,
        status: 500,
        json: async () => {
            throw new SyntaxError('Unexpected token < in JSON');
        },
    });
    try {
        await assert.rejects(
            requestApi('/api/todos'),
            (error) => error.status === 500
                && error.message === 'The request could not be completed (500).',
        );
    } finally {
        globalThis.fetch = originalFetch;
    }
});

test('an unreachable server is reported as a connection problem, not a crash', async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async () => {
        throw new TypeError('Failed to fetch');
    };
    try {
        await assert.rejects(
            requestApi('/api/todos'),
            (error) => error.status === undefined
                && error.message === 'The server could not be reached. Check your connection and try again.',
        );
    } finally {
        globalThis.fetch = originalFetch;
    }
});

test('a 401 response is distinguishable so the client can return to sign-in', async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async () => ({
        ok: false,
        status: 401,
        json: async () => ({ error: { code: 'unauthenticated', message: 'Authentication is required.' } }),
    });
    try {
        await requestApi('/api/dashboard');
        assert.fail('expected a rejection');
    } catch (error) {
        assert.equal(error.status, 401);
    } finally {
        globalThis.fetch = originalFetch;
    }
});

test('empty collections are returned as data, not as a missing response', async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async () => ({
        ok: true,
        json: async () => ({ data: { items: [] }, meta: { pagination: { total: 0, page: 1 } } }),
    });
    try {
        const data = await requestApi('/api/todos');

        assert.deepEqual(data.items, []);
        assert.equal(data.meta.pagination.total, 0);
    } finally {
        globalThis.fetch = originalFetch;
    }
});

test('emailed account links are read from the fragment only when the token is well formed', () => {
    const token = 'A'.repeat(21) + '-_' + 'z9'.repeat(10);
    assert.equal(token.length, 43);
    assert.deepEqual(parseAccountLink(`#invite=${token}`), { purpose: 'invitation', token });
    assert.deepEqual(parseAccountLink(`#reset=${token}`), { purpose: 'password_reset', token });
    assert.deepEqual(parseAccountLink('#reset=short'), { purpose: 'password_reset', token: null });
    assert.deepEqual(parseAccountLink(`#invite=${token}x`), { purpose: 'invitation', token: null });
    assert.deepEqual(parseAccountLink(`#invite=${token}\n`), { purpose: 'invitation', token: null });
    assert.deepEqual(parseAccountLink(`#invite=${token.slice(1)}+`), { purpose: 'invitation', token: null });
    assert.deepEqual(parseAccountLink(`#invite=${token.slice(1)}<`), { purpose: 'invitation', token: null });
    assert.equal(parseAccountLink(''), null);
    assert.equal(parseAccountLink(undefined), null);
    assert.equal(parseAccountLink('#main-content'), null);
    assert.equal(parseAccountLink(`#other=${token}`), null);
    assert.equal(parseAccountLink(`invite=${token}`), null);
});

test('a new password must meet the length rule and match its confirmation', () => {
    assert.equal(PASSWORD_MIN_LENGTH, 8);
    assert.equal(PASSWORD_MAX_LENGTH, 255);
    assert.match(newPasswordProblem('', ''), /at least 8 characters/);
    assert.match(newPasswordProblem('seven77', 'seven77'), /at least 8 characters/);
    assert.match(newPasswordProblem('x'.repeat(256), 'x'.repeat(256)), /at most 255 characters/);
    assert.match(newPasswordProblem('long enough', 'long enougH'), /do not match/);
    assert.match(newPasswordProblem('long enough', undefined), /do not match/);
    assert.equal(newPasswordProblem('long enough', 'long enough'), '');
    assert.equal(newPasswordProblem('x'.repeat(255), 'x'.repeat(255)), '');
    // Length counts characters, as the server does, not UTF-16 code units.
    assert.equal(newPasswordProblem('🔑🔑🔑🔑🔑🔑🔑🔑', '🔑🔑🔑🔑🔑🔑🔑🔑'), '');
    assert.match(newPasswordProblem('🔑🔑🔑🔑', '🔑🔑🔑🔑'), /at least 8 characters/);
});

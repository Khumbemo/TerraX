import { expect, test } from '@playwright/test';
import { openMap, openTool, start } from './helpers';

const unique = (who: string) => `${who}.${Date.now()}.${Math.floor(Math.random() * 1e6)}@terrax.test`;

test('account: sign up keeps guest work, history and server projects follow the account', async ({ page, browser }) => {
  const errors = await start(page);
  // As a guest first: the analysis belongs to this browser only.
  await openTool(page, 'Terrain');
  await page.click('button:has-text("Try synthetic DEM")');
  await expect(page.locator('.report-card')).toContainText('Hypsometric integral');
  const jobs = await (await page.request.get('/api/jobs')).json();
  expect(jobs.jobs).toHaveLength(1);
  const jobId: string = jobs.jobs[0].id;
  const other = await browser.newContext();
  expect((await other.request.get(`/api/jobs/${jobId}`)).status()).toBe(404); // another browser cannot read it, even with the ID

  // Create an account: the guest's work moves into it.
  const email = unique('ana');
  await page.click('#account-button');
  await page.click('#account-tab-signup');
  await page.fill('#signup-email', email);
  await page.fill('#signup-password', 'correct horse battery');
  await page.click('#signup-submit');
  await expect(page.locator('.toast', { hasText: 'Account created' })).toBeVisible();
  await expect(page.locator('#account-button')).toHaveText(email);
  await page.click('#account-button');
  await expect(page.locator('.history-item')).toHaveCount(1);
  await expect(page.locator('.history-item').first()).toContainText('Terrain');
  await page.locator('.history-row').first().click();
  await expect(page.locator('.history-detail button:has-text("Save to Reports")')).toBeVisible();

  // Save a project on the server.
  await page.click('#account-tab-projects');
  await page.fill('#project-name', 'Kohima e2e');
  await page.click('#project-save');
  await expect(page.locator('.projects-panel .history-item')).toContainText('Kohima e2e');

  // Sign out, sign in on another device: the history and the project are there.
  await page.click('#account-tab-account');
  await page.click('#signout');
  await expect(page.locator('#account-button')).toHaveText('Sign in');
  const second = await other.newPage();
  await start(second);
  await second.click('#account-button');
  await second.fill('#signin-email', email);
  await second.fill('#signin-password', 'correct horse battery');
  await second.click('#signin-submit');
  await expect(second.locator('.toast', { hasText: `Signed in as ${email}` })).toBeVisible();
  await second.click('#account-button');
  await expect(second.locator('.history-item').first()).toContainText('Terrain');
  await second.click('#account-tab-projects');
  await second.locator('.history-item', { hasText: 'Kohima e2e' }).locator('button:has-text("Open")').click();
  await expect(second.locator('.toast', { hasText: '“Kohima e2e” opened' })).toBeVisible();
  expect((await second.request.get(`/api/jobs/${jobId}`)).status()).toBe(200);
  await other.close();
  expect(errors).toEqual([]);
});

test('a project someone else saved meanwhile is not replaced without asking', async ({ page, browser }) => {
  const errors = await start(page);
  const email = unique('owner');
  await page.click('#account-button');
  await page.click('#account-tab-signup');
  await page.fill('#signup-email', email);
  await page.fill('#signup-password', 'correct horse battery');
  await page.click('#signup-submit');
  await expect(page.locator('#account-button')).toHaveText(email);
  await page.click('#account-button');
  await page.click('#account-tab-projects');
  await page.fill('#project-name', 'Shared plot');
  await page.click('#project-save');
  const row = page.locator('.projects-panel .history-item', { hasText: 'Shared plot' });
  await row.locator('button:has-text("Open")').click();
  await expect(page.locator('.toast', { hasText: '“Shared plot” opened' })).toBeVisible();

  // A second device saves the project, and this one loads the list again afterwards: it has still not seen that version.
  const other = await browser.newContext();
  await other.request.post('/api/auth/login', { data: { email, password: 'correct horse battery' } });
  const id: string = (await (await other.request.get('/api/projects')).json()).projects[0].id;
  const saved = async () => (await (await other.request.get(`/api/projects/${id}`)).json()).data;
  const notes = async () => (await saved()).notes;
  expect((await other.request.put(`/api/projects/${id}`, { data: { data: { ...(await saved()), notes: 'from the other device' } } })).status()).toBe(200);
  await page.reload();
  await page.click('#account-button');
  await page.click('#account-tab-projects');

  const asked: string[] = [];
  let answers = [true, false];
  page.on('dialog', d => {
    asked.push(d.message());
    return answers.shift() ? d.accept() : d.dismiss();
  });
  await row.locator('button:has-text("Update with current")').click();
  await expect.poll(() => asked.length).toBe(2);
  expect(asked[1]).toContain('changed on the server');
  await expect(page.locator('.toast', { hasText: 'was not replaced' })).toBeVisible();
  expect(await notes()).toBe('from the other device');

  answers = [true, true];
  await row.locator('button:has-text("Update with current")').click();
  await expect(page.locator('.toast', { hasText: '“Shared plot” updated.' })).toBeVisible();
  expect(await notes()).toBeUndefined();

  // It has seen its own version now: no second question.
  answers = [true];
  await row.locator('button:has-text("Update with current")').click();
  await expect.poll(() => asked.length).toBe(5);
  await expect(page.locator('.toast', { hasText: '“Shared plot” updated.' }).last()).toBeVisible();
  expect(asked).toHaveLength(5);
  await other.close();
  expect(errors).toEqual([]);
});

test('single sign-on says when it removed the password of an account that was not confirmed', async ({ page }) => {
  await page.goto('/?signin=sso&password=removed');
  await expect(page.locator('.modal-backdrop')).toContainText('password set before was removed');
  expect(new URL(page.url()).search).toBe('');
});

test('admin: usage, accounts and errors reported from a browser', async ({ page }) => {
  await start(page);
  // A browser error is reported to the server on its own.
  const marker = `e2e boom ${Date.now()}`;
  const reported = page.waitForResponse(r => r.url().endsWith('/api/client-errors') && r.status() === 204);
  await page.evaluate(m => setTimeout(() => { throw new Error(m); }), marker);
  await reported;
  await page.click('#account-button');
  await page.fill('#signin-email', 'admin@terrax.test');
  await page.fill('#signin-password', 'e2e admin passphrase');
  await page.click('#signin-submit');
  await page.click('#account-button');
  await page.click('#account-tab-admin');
  await expect(page.locator('#admin-stats')).toContainText('Accounts');
  await expect(page.locator('#admin-health')).toContainText('Everything is working');
  await page.click('#admin-section-accounts');
  await expect(page.locator('#admin-users')).toContainText('admin@terrax.test');
  // The long Admin page must not squeeze the tab bar (it clips its overflow, so a squeezed bar hides the labels).
  const tabs = await page.locator('.account-tabs').evaluate(el => ({ client: el.clientHeight, scroll: el.scrollHeight }));
  expect(tabs.client).toBeGreaterThanOrEqual(tabs.scroll);
  await page.click('#admin-section-errors');
  await page.selectOption('#admin-error-source', 'client');
  await expect(page.locator('#admin-errors')).toContainText(marker);
  const metrics = await page.request.get('/api/metrics');
  expect(metrics.status()).toBe(200);
  expect(await metrics.text()).toContain('terrax_http_requests_total');
});

test('a server that requires accounts shows only the sign-in page until signed in', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', e => errors.push(e.message));
  // As TERRAX_AUTH=required answers before sign-in (the sign-in itself is the real one).
  let required = true;
  await page.route('**/api/auth/me', async route => {
    if (!required) return route.fallback();
    await route.fulfill({ contentType: 'application/json', body: JSON.stringify({ mode: 'required', signup: 'closed', user: null, guest: false }) });
  });
  await page.goto('/');
  await expect(page.locator('.account-page')).toContainText('This TerraX server needs an account');
  await expect(page.locator('#account-tab-signup')).toHaveCount(0); // sign-up closed
  await expect(page.locator('#operator-name')).toHaveCount(0);
  required = false;
  await page.fill('#signin-email', 'admin@terrax.test');
  await page.fill('#signin-password', 'wrong password here');
  await page.click('#signin-submit');
  await expect(page.locator('.form-error')).toContainText('not right');
  await page.fill('#signin-password', 'e2e admin passphrase');
  await page.click('#signin-submit');
  await expect(page.locator('.login-note', { hasText: 'Signed in as admin@terrax.test' })).toBeVisible();
  await expect(page.locator('.modal-backdrop')).toHaveCount(0); // no dialog left over from before signing in
  expect(errors).toEqual([]);
});

/** RFC 6238 TOTP (HMAC-SHA1, 30 s, 6 digits), as an authenticator app computes it. */
async function totp(secret: string, offset = 0): Promise<string> {
  const { createHmac } = await import('node:crypto');
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
  let bits = '';
  for (const ch of secret.replace(/\s/g, '')) bits += alphabet.indexOf(ch).toString(2).padStart(5, '0');
  const key = Buffer.from(bits.match(/.{8}/g)!.map(b => parseInt(b, 2)));
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000) + offset));
  const mac = createHmac('sha1', key).update(counter).digest();
  const o = mac[mac.length - 1] & 0x0f;
  return String((mac.readUInt32BE(o) & 0x7fffffff) % 1e6).padStart(6, '0');
}

test('two-factor sign-in, signing out other devices and the audit log', async ({ page, browser }) => {
  const errors = await start(page);
  const email = unique('totp');
  await page.click('#account-button');
  await page.click('#account-tab-signup');
  await page.fill('#signup-email', email);
  await page.fill('#signup-password', 'correct horse battery');
  await page.click('#signup-submit');
  await expect(page.locator('#account-button')).toHaveText(email);

  // Set up an authenticator: a QR code and the key; the first code turns it on and shows recovery codes.
  await page.click('#account-button');
  await page.click('#account-tab-account');
  await page.click('#totp-start');
  await expect(page.locator('#totp-setup svg.qr-code')).toBeVisible();
  const secret = (await page.locator('#totp-secret').innerText()).replace(/\s/g, '');
  expect(secret).toMatch(/^[A-Z2-7]{32}$/);
  await page.fill('#totp-code', await totp(secret));
  await page.click('#totp-enable');
  await expect(page.locator('#recovery-codes pre')).toContainText(/^[a-z2-9]{4}-[a-z2-9]{4}-[a-z2-9]{4}/);
  const recovery = (await page.locator('#recovery-codes pre').innerText()).split('\n')[0];

  // Another device: the password alone is not enough; a recovery code is.
  const other = await browser.newContext();
  const second = await other.newPage();
  await start(second);
  await second.click('#account-button');
  await second.fill('#signin-email', email);
  await second.fill('#signin-password', 'correct horse battery');
  await second.click('#signin-submit');
  await expect(second.locator('#signin-code')).toBeVisible();
  await expect(second.locator('#account-button')).toHaveText('Sign in');
  await second.fill('#signin-code', recovery);
  await second.click('#signin-submit');
  await expect(second.locator('.toast', { hasText: `Signed in as ${email}` })).toBeVisible();

  // The first device lists both and signs the second one out.
  await page.click('#account-tab-history');
  await page.click('#account-tab-account');
  await expect(page.locator('#sessions .history-item')).toHaveCount(2);
  await expect(page.locator('#sessions')).toContainText('(this device)');
  await page.click('#sessions-end-others');
  await expect(page.locator('.toast', { hasText: 'Signed out 1 other device' })).toBeVisible();
  await expect(page.locator('#sessions .history-item')).toHaveCount(1);
  expect((await (await second.request.get('/api/auth/me')).json()).user).toBeNull();
  await other.close();

  // The administrator sees it all in the audit log.
  await page.click('#signout'); // the dialog stays open, on the sign-in form
  await page.click('#account-tab-signin');
  await page.fill('#signin-email', 'admin@terrax.test');
  await page.fill('#signin-password', 'e2e admin passphrase');
  await page.click('#signin-submit');
  await page.click('#account-button');
  await page.click('#account-tab-admin');
  await page.click('#admin-section-audit');
  await page.fill('#admin-audit-q', email);
  for (const action of ['auth.signup', 'auth.2fa_enabled', 'auth.login', 'auth.sessions_ended']) await expect(page.locator('#admin-audit')).toContainText(action);
  expect(await page.locator('#admin-audit').innerText()).not.toContain(recovery);
  expect(errors).toEqual([]);
});

test('links back from e-mail and single sign-on open the right form and leave the address bar clean', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/api/auth/reset', route => route.fulfill({ contentType: 'application/json', body: JSON.stringify({ ok: true, email: 'r@terrax.test' }) }));
  await page.goto('/?reset=the-token-from-the-mail');
  await expect(page.locator('#reset-password')).toBeVisible();
  expect(page.url()).not.toContain('the-token');
  const sent = page.waitForRequest(r => r.url().endsWith('/api/auth/reset'));
  await page.fill('#reset-password', 'a brand new passphrase');
  await page.click('#reset-submit');
  expect((await sent).postDataJSON()).toEqual({ token: 'the-token-from-the-mail', password: 'a brand new passphrase' });
  await expect(page.locator('.toast', { hasText: 'New password set for r@terrax.test' })).toBeVisible();
  await expect(page.locator('#signin-email')).toBeVisible();

  await page.goto('/?signin_error=That%20sign-in%20took%20too%20long');
  await expect(page.locator('[role=dialog] .notice')).toContainText('That sign-in took too long');
  expect(page.url()).not.toContain('signin_error');
  // A confirmation link that is no longer valid says so.
  await page.goto('/?verify=expired-token');
  await expect(page.locator('[role=dialog] .notice')).toContainText('not valid any more');
  expect(errors).toEqual([]);
});

test('owner controls: site settings reach everyone, About shows the contact; tools open full screen', async ({ page, browser }) => {
  const errors = await start(page);
  await page.click('#account-button');
  await page.fill('#signin-email', 'admin@terrax.test');
  await page.fill('#signin-password', 'e2e admin passphrase');
  await page.click('#signin-submit');
  await page.click('#account-button');
  // The account window fills the screen.
  const box = await page.locator('.account-modal').boundingBox();
  const vp = page.viewportSize()!;
  expect(box!.width).toBeGreaterThanOrEqual(vp.width - 1);
  expect(box!.height).toBeGreaterThanOrEqual(vp.height - 1);
  await page.click('#account-tab-admin');
  await page.click('#admin-section-site');
  const note = `Announcement ${Date.now()}`;
  await page.fill('#admin-site-announcement', note);
  await page.fill('#admin-site-contact-name', 'TerraX e2e lab');
  await page.fill('#admin-site-support-email', 'support@example.org');
  await page.fill('#admin-site-contact-phone', '+91 98765 43210, 0123-456789');
  await page.click('#admin-site-save');
  await expect(page.getByText('Site settings saved')).toBeVisible();
  await page.click('#admin-section-system');
  await expect(page.locator('#admin-config')).toContainText('Database type');
  await page.click('#admin-backup-now');
  await expect(page.locator('#admin-backups tbody tr').first()).toBeVisible();

  // Another visitor (a guest) sees the announcement and the contact. (Maintenance is tested in pytest: pausing analyses
  // here would fail the other tests running in parallel on this server.)
  const other = await (await browser.newContext()).newPage();
  await start(other, 'Visitor');
  await expect(other.locator('#site-announcement')).toContainText(note);
  await other.click('#nav-settings');
  await other.click('button[role=tab]:has-text("About")');
  await expect(other.locator('#about-contact')).toContainText('TerraX e2e lab');
  await expect(other.locator('#about-contact a[href^="mailto:support@example.org"]')).toBeVisible();
  await expect(other.locator('#about-contact a[href="tel:+919876543210"]')).toHaveText('+91 98765 43210');
  await expect(other.locator('#about-contact a[href="tel:0123456789"]')).toBeVisible();
  await expect(other.locator('#about-tab')).toContainText('© 2026 Khumbemo T. Humtsoe. All rights reserved.');
  await other.keyboard.press('Escape');
  // A tool takes the whole screen: the side panels step aside, the open part of the map is beside the tool, and they come back after.
  await expect(other.locator('.telemetry-panel')).toBeVisible();
  await openTool(other, 'Terrain');
  await expect(other.locator('.terrax-workspace.focus')).toBeVisible();
  await expect(other.locator('.telemetry-panel')).toBeHidden();
  await expect(other.locator('.right-links-panel')).toBeHidden();
  const map = await openMap(other);
  const tool = await other.locator('.tool-workspace').boundingBox();
  expect(map.x).toBeGreaterThan(tool!.x + tool!.width - 1); // beside it, on the right
  await other.click('button:has-text("← All tools")');
  await expect(other.locator('.telemetry-panel')).toBeVisible();

  // Back to normal for the other tests.
  await page.click('#admin-section-site');
  await page.fill('#admin-site-announcement', '');
  await page.fill('#admin-site-contact-name', '');
  await page.fill('#admin-site-support-email', '');
  await page.fill('#admin-site-contact-phone', '');
  await page.click('#admin-site-save');
  await expect(page.getByText('Site settings saved')).toBeVisible();
  expect(errors).toEqual([]);
});

test('sign-in card: one switch for sign-in and sign-up, show password, keep me signed in, back to guest', async ({ page }) => {
  await page.goto('/');
  await page.click('#gate-signin');
  const card = page.locator('.auth-card');
  await expect(card.locator('.brand-title')).toHaveText('TerraX');
  await expect(page.locator('#account-tab-signin')).toHaveAttribute('aria-selected', 'true');
  await page.fill('#signin-password', 'secret words');
  await expect(page.locator('#signin-password')).toHaveAttribute('type', 'password');
  await card.locator('.pw-toggle').click();
  await expect(page.locator('#signin-password')).toHaveAttribute('type', 'text');
  await expect(page.locator('#signin-remember')).toBeChecked();
  // Create account: the strength guide and the 8-character rule.
  await page.click('#account-tab-signup');
  await page.fill('#signup-password', 'short');
  await expect(card.locator('.auth-rule')).not.toHaveClass(/ok/);
  await page.fill('#signup-password', 'correct horse battery');
  await expect(card.locator('.auth-rule')).toHaveClass(/ok/);
  await expect(card.locator('.pw-meter i.on')).toHaveCount(3);
  // Not kept signed in: the session cookie ends with the browser.
  const email = unique('keep');
  await page.fill('#signup-email', email);
  await page.click('#signup-submit');
  await expect(page.locator('.toast', { hasText: 'Account created' })).toBeVisible();
  await page.click('#operator-name');
  await page.click('button:has-text("Start session")');
  await page.click('#account-button');
  await page.click('#account-tab-account');
  await page.click('#signout');
  await page.click('#account-tab-signin');
  await page.fill('#signin-email', email);
  await page.fill('#signin-password', 'correct horse battery');
  await page.uncheck('#signin-remember');
  await page.click('#signin-submit');
  await expect(page.locator('.toast', { hasText: `Signed in as ${email}` })).toBeVisible();
  const session = (await page.context().cookies()).find(c => c.name === 'terrax_session');
  expect(session?.expires).toBe(-1);
});

test('a session the server no longer knows brings back the sign-in form, not a stale account', async ({ page }) => {
  const errors = await start(page);
  await page.click('#account-button');
  await page.fill('#signin-email', 'admin@terrax.test');
  await page.fill('#signin-password', 'e2e admin passphrase');
  await page.click('#signin-submit');
  await expect(page.locator('#account-button')).not.toHaveText('Sign in');
  await page.keyboard.press('Escape');
  // The server forgets the session, as when it moves to another database: it answers as TERRAX_AUTH=required does.
  await page.route('**/api/auth/me', route => route.fulfill({ contentType: 'application/json', body: JSON.stringify({ mode: 'required', signup: 'open', user: null, guest: false }) }));
  await page.route('**/api/samples', route => route.fulfill({ status: 401, contentType: 'application/json', body: JSON.stringify({ detail: 'Sign in to use TerraX on this server.' }) }));
  await openTool(page, 'Terrain');
  await page.click('button:has-text("Try synthetic DEM")');
  await expect(page.locator('#signin-email')).toBeVisible();
  await expect(page.locator('.history-item, #account-tab-history')).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('history and admin list every analysis by its tool\'s name, also one of a tool that is gone', async ({ page }) => {
  await start(page);
  await page.click('#account-button');
  await page.fill('#signin-email', 'admin@terrax.test');
  await page.fill('#signin-password', 'e2e admin passphrase');
  await page.click('#signin-submit');
  await expect(page.locator('#account-button')).toHaveText('Administrator');
  const jobs = ['water', 'sentinel_composite', 'landsat', 'gone'].map((tool, i) => ({ id: `j${i}`, tool, name: `file ${i}`, state: 'done', created: 1_780_000_000 - i, seconds: 1, expired: false }));
  await page.route('**/api/jobs?limit=100', r => r.fulfill({ json: { jobs } }));
  await page.click('#account-button');
  await page.click('#account-tab-history');
  await expect(page.locator('.history-tool')).toHaveText(['Water & floods', 'Sentinel-2 composite', 'Landsat scene', 'gone']);
  await page.click('#account-tab-admin');
  await page.click('#admin-section-jobs');
  await expect(page.locator('#admin-job-tool option[value="landsat_composite"]')).toHaveText('Landsat composite');
});

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

const dist = path.join(__dirname, '..', 'v2', 'frontend', 'dist');
const origin = 'https://wansim-remember.test';
const user = { id: 'user-1', username: 'operador', role: 'operator', enabled: true };

// Comprueba la persistencia de la sesión del navegador al recordar el acceso.
async function main() {
  const browser = await chromium.launch({ headless: true });
  try {
    const context = await browser.newContext({ locale: 'es-MX' });
    await context.route(`${origin}/**`, async route => {
      const request = route.request();
      const url = new URL(request.url());
      const headers = await request.allHeaders();

      if (url.pathname === '/health') {
        return route.fulfill({ json: { ok: true, version: '5.0.0', execution_mode: 'dry-run', users_configured: true } });
      }
      if (url.pathname === '/api/v2/auth/login') {
        assert.equal(request.postDataJSON().remember, true);
        assert.equal(headers['x-wan-sim-session'], 'cookie');
        return route.fulfill({
          headers: { 'Set-Cookie': 'wansim_session=fixture; Path=/api/v2; Max-Age=3600; HttpOnly; Secure; SameSite=Strict' },
          json: { user, token: 'fixture', remember: true, expires_at: new Date(Date.now() + 3600000).toISOString() },
        });
      }
      if (url.pathname === '/api/v2/auth/me') {
        if (headers['x-wan-sim-session'] !== 'cookie' || !headers.cookie?.includes('wansim_session=fixture')) {
          return route.fulfill({ status: 401, json: { detail: 'Sesión inválida.' } });
        }
        assert.equal(headers.authorization, undefined);
        return route.fulfill({ json: { ...user, auth: 'session' } });
      }
      if (url.pathname === '/api/v2/auth/logout') {
        assert.match(headers.cookie, /wansim_session=fixture/);
        return route.fulfill({
          headers: { 'Set-Cookie': 'wansim_session=; Path=/api/v2; Max-Age=0' },
          json: { ok: true },
        });
      }
      if (url.pathname.startsWith('/api/')) return route.fulfill({ status: 404, json: {} });

      const file = path.join(dist, url.pathname === '/' ? 'index.html' : url.pathname);
      return fs.existsSync(file) ? route.fulfill({ path: file }) : route.fulfill({ status: 404 });
    });

    const firstTab = await context.newPage();
    await firstTab.goto(origin);
    await firstTab.getByLabel('Usuario', { exact: true }).fill(user.username);
    await firstTab.getByLabel('Contraseña').fill('browser-password-1234');
    await firstTab.getByRole('checkbox', { name: /Recordar sesión/ }).check();
    await firstTab.getByRole('button', { name: 'Iniciar sesión' }).click();
    await firstTab.getByText(user.username, { exact: true }).waitFor();
    assert.equal(await firstTab.evaluate(() => sessionStorage.getItem('wansim-session-token')), null);
    await firstTab.close();

    const newTab = await context.newPage();
    await newTab.goto(origin);
    await newTab.getByText(user.username, { exact: true }).waitFor();
    await Promise.all([
      newTab.waitForResponse(response => response.url().endsWith('/auth/logout') && response.ok()),
      newTab.getByTitle('Cerrar sesión').click(),
    ]);
    assert.equal((await context.cookies()).some(cookie => cookie.name === 'wansim_session'), false);
    await newTab.reload();
    await newTab.getByRole('button', { name: 'Iniciar sesión' }).waitFor();
    console.log('ReactUI: la sesión recordada sobrevive al cierre de pestaña y se borra al salir.');
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});

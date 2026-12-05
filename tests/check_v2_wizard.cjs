const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

const dist = path.join(__dirname, '..', 'v2', 'frontend', 'dist');

// Recorre el asistente y verifica el plan enviado desde el navegador.
async function main() {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.addInitScript(() => {
      window.sessionStorage.setItem('wansim-api-key', 'browser-test-key');
      window.localStorage.setItem('wansim-locale', 'es');
    });
    let createdPayload = null;
    await page.route('http://wansim-v2.test/**', async route => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.pathname === '/health') return route.fulfill({ json: { ok: true, version: '5.0.0', execution_mode: 'host' } });
      if (url.pathname === '/api/v2/preferences/appearance') return route.fulfill({ json: { primary: '#01a982', secondary: '#00c8ff', header: '#073b4c', background: '#f3f7f8', surface: '#ffffff', text: '#102f3b', icon: 'router', font: 'system', panel_name: 'RYUZ WAN SIM - Panel de Control', login_message: 'Laboratorio seguro', brand_image: '' } });
      if (url.pathname === '/api/v2/auth/me') return route.fulfill({ json: { id: 'legacy-api-key', username: 'legacy-api-key', role: 'admin', auth: 'api_key' } });
      if (url.pathname === '/api/v2/operations/overview') return route.fulfill({ json: {
        execution_mode: 'host', active_configuration: null, deployments: [], leases: [], services: [],
        interfaces: [
          { name: 'ens160', mac: '00:50:56:00:00:01', state: 'UP', ips: ['192.0.2.20'], rx_bytes: 1000, tx_bytes: 2000, is_management: true },
          { name: 'ens192', mac: '00:50:56:00:00:02', state: 'UP', ips: [], rx_bytes: 0, tx_bytes: 0, is_management: false },
          { name: 'ens224', mac: '00:50:56:00:00:03', state: 'DOWN', ips: [], rx_bytes: 0, tx_bytes: 0, is_management: false },
        ],
      } });
      if (url.pathname === '/api/v2/deployments') return route.fulfill({ json: [] });
      if (url.pathname === '/api/v2/telegram/bots') return route.fulfill({ json: [] });
      if (url.pathname === '/api/v2/configurations' && request.method() === 'GET') return route.fulfill({ json: [] });
      if (url.pathname === '/api/v2/configurations' && request.method() === 'POST') {
        const body = request.postDataJSON();
        createdPayload = body.config;
        return route.fulfill({ json: { id: 'cfg-browser-1', name: body.name, state: 'DRAFT', config: body.config, created_at: new Date().toISOString(), updated_at: new Date().toISOString() } });
      }
      if (url.pathname === '/api/v2/configurations/cfg-browser-1/plan') return route.fulfill({ json: {
        configuration_id: 'cfg-browser-1', execution_mode: 'host', management_confirmation_phrase: 'RIESGO ens160 cfg-browser-1',
        actions: [{ id: 'wan-up-1', phase: 'prepare', description: 'Activar WAN ens160', command: ['ip', 'link', 'set', 'ens160', 'up'] }],
        preflight: { ok: true, can_apply: true, mode: 'host', missing_interfaces: [], selected_interfaces: ['ens160', 'ens192'], management_interfaces: ['ens160'], protected_interfaces: ['ens160'], requires_management_confirmation: true, issues: [{ severity: 'warning', code: 'management_interface', title: 'ens160 transporta la administración', detail: 'Se activará recuperación automática.', interfaces: ['ens160'] }] },
        comparison: { current_name: 'Sin configuración activa', proposed_name: 'Topología WAN_SIM 2.0', current: ['Sin configuración activa'], proposed: ['Enlace 1: ens192 -> ens160'], changes: ['Agregar: Enlace 1: ens192 -> ens160'] },
      } });
      if (url.pathname === '/api/v2/configurations/cfg-browser-1/deploy' && request.method() === 'POST') return route.abort('failed');
      const localPath = url.pathname === '/' ? path.join(dist, 'index.html') : path.join(dist, url.pathname);
      if (fs.existsSync(localPath) && fs.statSync(localPath).isFile()) {
        const extension = path.extname(localPath);
        const contentType = extension === '.js' ? 'text/javascript' : extension === '.css' ? 'text/css' : 'text/html';
        return route.fulfill({ body: fs.readFileSync(localPath), contentType });
      }
      return route.fulfill({ status: 404, body: 'not found' });
    });

    await page.goto('http://wansim-v2.test/');
    const baselineWidth = await page.evaluate(() => document.documentElement.scrollWidth);
    await page.locator('.topology-preview').getByRole('button', { name: 'Vista humana' }).click();
    await page.getByText('Engine / L3', { exact: true }).waitFor();
    const layout = await page.evaluate(width => ({ baselineWidth: width, innerWidth: window.innerWidth, scrollWidth: document.documentElement.scrollWidth, offenders: [...document.querySelectorAll('*')].map(element => ({ tag: element.tagName, className: String(element.className), text: (element.textContent || '').trim().slice(0, 80), left: Math.ceil(element.getBoundingClientRect().left), right: Math.ceil(element.getBoundingClientRect().right) })).filter(item => item.right > window.innerWidth + 1).sort((left, right) => right.right - left.right).slice(0, 5) }), baselineWidth);
    assert.ok(layout.scrollWidth <= layout.innerWidth && layout.scrollWidth <= layout.baselineWidth, `Human topology must not create document-level horizontal scrolling: ${JSON.stringify(layout)}`);
    await page.locator('.topology-preview').getByRole('button', { name: 'Vista técnica' }).click();
    await page.getByRole('button', { name: /Revisión/ }).click();
    await page.getByRole('button', { name: 'Revisar cambio' }).click();
    await page.getByText(/Selecciona la interfaz WAN, LAN en el paso Interfaces/).waitFor();
    assert.equal(createdPayload, null);
    await page.getByRole('button', { name: /Interfaces/ }).click();
    await page.getByText('3 interfaces detectadas').waitFor();
    assert.match(await page.locator('.interface-inventory').innerText(), /ens160.*Administración/s);
    await page.getByRole('button', { name: 'Usar recomendación' }).click();
    const selectors = page.locator('fieldset select');
    assert.equal(await selectors.nth(0).inputValue(), 'ens192');
    assert.equal(await selectors.nth(1).inputValue(), 'ens224');
    await selectors.nth(0).selectOption('ens160');
    await page.getByRole('button', { name: /Red/ }).click();
    await page.getByRole('button', { name: /Revisión/ }).click();
    await page.getByRole('button', { name: 'Revisar cambio' }).click();
    assert.equal(createdPayload.topology, 'nat');
    assert.ok(createdPayload.l3, 'NAT payload must include the l3 section');
    assert.equal(createdPayload.bridge, undefined, 'NAT payload must not include the inactive bridge section');
    await page.getByText('ens160 transporta la administración').waitFor();
    assert.match(await page.locator('.comparison').innerText(), /ACTUAL.*PROPUESTA/s);
    await page.getByRole('button', { name: 'Desplegar cambio' }).click();
    await page.getByRole('heading', { name: 'Confirmar cambios reales' }).waitFor();
    assert.match(await page.locator('.modal-panel').innerText(), /RIESGO ens160 cfg-browser-1/);
    fs.mkdirSync('test-results', { recursive: true });
    await page.screenshot({ path: 'test-results/v2-wizard-desktop.png', fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.screenshot({ path: 'test-results/v2-wizard-mobile.png', fullPage: true });
    await page.getByLabel('Confirmación del cambio').fill('APLICAR cfg-browser-1');
    await page.getByLabel('Confirmación de riesgo').fill('RIESGO ens160 cfg-browser-1');
    await page.getByRole('button', { name: 'Aplicar cambios' }).click();
    await page.getByText(/Se perdió la respuesta del despliegue/).waitFor();
    assert.equal(await page.getByRole('dialog').count(), 0, 'A failed submit must reveal the notice instead of leaving the modal open');
    assert.equal(await page.getByRole('button', { name: 'Desplegar cambio' }).isEnabled(), true);
    assert.deepEqual(errors, []);
    console.log('ReactUI V4.2: wizard, topology views, management guard and lost-response handling passed.');
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });

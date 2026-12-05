const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

const dist = path.join(__dirname, '..', 'v2', 'frontend', 'dist');

// Recorre las pantallas de administración y comprueba sus operaciones en el navegador.
async function main() {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    let githubTokenConfigured = false;
    let profile;
    let scenarioRun;
    await page.addInitScript(() => window.sessionStorage.setItem('wansim-api-key', 'browser-test-key'));
    await page.route('http://wansim-admin.test/**', async route => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.pathname === '/health') return route.fulfill({ json: { ok: true, version: '5.0.0', execution_mode: 'dry-run' } });
      if (url.pathname === '/api/v2/auth/me') return route.fulfill({ json: { id: 'legacy-api-key', username: 'bootstrap-admin', role: 'admin', auth: 'api_key' } });
      if (url.pathname === '/api/v2/operations/overview') return route.fulfill({ json: { execution_mode: 'dry-run', active_configuration: null, deployments: [], leases: [], services: [], interfaces: [{ name: 'ens192', mac: '00:50:56:00:00:02', state: 'UP', ips: [], rx_bytes: 1000, tx_bytes: 2000, rx_mbps: 10.25, tx_mbps: 4.5, total_mbps: 14.75, is_management: false, netem: { active: true, delay_ms: 40, jitter_ms: 5, loss_percent: 1 } }] } });
      if (url.pathname === '/api/v2/operations/captures') return route.fulfill({ json: [] });
      if (url.pathname === '/api/v2/scenarios') {
        if (request.method() === 'POST') {
          const draft = request.postDataJSON();
          assert.equal(draft.interface, 'ens192');
          assert.deepEqual(draft.phases.map(phase => phase.duration_seconds), [15, 30, 15]);
          profile = { id: 'scenario-1', ...draft };
          return route.fulfill({ status: 201, json: profile });
        }
        return route.fulfill({ json: profile ? [profile] : [] });
      }
      if (url.pathname === '/api/v2/scenario-runs') return route.fulfill({ json: scenarioRun ? [scenarioRun] : [] });
      if (url.pathname === '/api/v2/scenario-runs/scenario-1') {
        scenarioRun = {
          id: 'run-1', profile_id: profile.id, profile, mode: 'dry-run', status: 'RUNNING',
          phase_index: 0, phases: [], created_at: new Date().toISOString(),
        };
        return route.fulfill({ status: 201, json: scenarioRun });
      }
      if (url.pathname === '/api/v2/scenario-runs/run-1/cancel') {
        scenarioRun = { ...scenarioRun, status: 'CANCELLED' };
        return route.fulfill({ json: scenarioRun });
      }
      if (url.pathname === '/api/v2/deployments') return route.fulfill({ json: [] });
      if (url.pathname === '/api/v2/telegram/bots') return route.fulfill({ json: [{ id: 'bot-ubuntu', name: 'Ubuntu NOC', token_hint: '123456…demo', allowed_chat_ids: [1001], permission: 'operate', enabled: true, webhook_url: null, created_at: new Date().toISOString(), updated_at: new Date().toISOString() }] });
      if (url.pathname === '/api/v2/configurations') return route.fulfill({ json: [{ id: 'config-active', name: 'Laboratorio activo', state: 'ACTIVE', hidden: false, config: { topology: 'bridge', dhcpEnabled: false, l3: { segment: '10.254', links: [] }, bridge: { pairs: [{ input: 'ens160', output: 'ens192' }] } }, created_at: new Date().toISOString(), updated_at: new Date().toISOString() }, { id: 'config-draft', name: 'Borrador de sucursal', state: 'DRAFT', hidden: false, config: { topology: 'bridge', dhcpEnabled: false, l3: { segment: '10.254', links: [] }, bridge: { pairs: [{ input: 'ens224', output: 'ens256' }] } }, created_at: new Date().toISOString(), updated_at: new Date().toISOString() }] });
      if (url.pathname === '/api/v2/recovery/snapshots') return route.fulfill({ json: [{ id: 'snapshot-0001', configuration_id: 'config-0001', created_at: new Date().toISOString(), version: '2.0.12-rev1', checksum: 'abc123', integrity: true, topology: 'nat' }] });
      if (url.pathname === '/api/v2/recovery/backups') return route.fulfill({ json: [{ name: 'wansim-2.0.8-prestable.tar.gz', size: 3145728, created_at: new Date().toISOString(), checksum: 'def456', integrity: true }] });
      if (url.pathname === '/api/v2/operations/doctor') return route.fulfill({ json: { generated_at: new Date().toISOString(), status: 'ok', summary: { ok: 2, warning: 0, error: 0 }, checks: [{ component: 'database', status: 'ok', title: 'Integridad SQLite', detail: 'ok', remediation: '', restart_service: '' }, { component: 'telegram', status: 'ok', title: 'Bots de Telegram', detail: '1 habilitado; 1 por polling automático y 0 por webhook HTTPS.', remediation: '', restart_service: '' }] } });
      if (url.pathname === '/api/v2/audit/events') return route.fulfill({ json: [{ id: 'audit-1', actor: 'bootstrap-admin', role: 'admin', action: 'recovery.restore', target: 'snapshot-0001', detail: {}, created_at: new Date().toISOString() }] });
      if (url.pathname === '/api/v2/auth/users') return route.fulfill({ json: [{ id: 'user-1', username: 'bootstrap-admin', role: 'admin', enabled: true, created_at: new Date().toISOString(), updated_at: new Date().toISOString() }] });
      if (url.pathname === '/api/v2/system/releases') return route.fulfill({ json: { ok: true, current: '5.0.0', latest: 'v5.0.0', latest_stable: 'v5.0.0', update_available: false, releases: ['v5.0.0', 'v4.1.0-stable', 'v3.0.1-stable'] } });
      if (url.pathname === '/api/v2/system/github-token') {
        if (request.method() === 'PUT') {
          assert.deepEqual(request.postDataJSON(), { token: 'fixture_github_pat_read_only' });
          githubTokenConfigured = true;
        } else if (request.method() === 'DELETE') {
          githubTokenConfigured = false;
        }
        return route.fulfill({ json: { configured: githubTokenConfigured, can_set: true } });
      }
      if (url.pathname === '/api/v2/system/tls') return route.fulfill({ json: { installed: true, valid: true, mode: 'pem', subject: 'CN=wansim.test', issuer: 'CN=WAN_SIM CA', expires_at: 'Dec 31 23:59:59 2027 GMT' } });
      if (url.pathname === '/api/v2/preferences/appearance') return route.fulfill({ json: { primary: '#01a982', secondary: '#00c8ff', header: '#073b4c', background: '#f3f7f8', surface: '#ffffff', text: '#102f3b', icon: 'router', font: 'system', panel_name: 'RYUZ WAN SIM - Panel de Control', login_message: 'Laboratorio seguro', brand_image: '' } });
      const localPath = url.pathname === '/' ? path.join(dist, 'index.html') : path.join(dist, url.pathname);
      if (fs.existsSync(localPath) && fs.statSync(localPath).isFile()) {
        const extension = path.extname(localPath);
        const contentType = extension === '.js' ? 'text/javascript' : extension === '.css' ? 'text/css' : 'text/html';
        return route.fulfill({ body: fs.readFileSync(localPath), contentType });
      }
      return route.fulfill({ status: 404, json: { detail: `not mocked: ${url.pathname}` } });
    });

    await page.goto('http://wansim-admin.test/');
    await page.waitForTimeout(500);
    if (errors.length) throw new Error(`Errores al montar ReactUI: ${errors.join(' | ')}`);
    if (!await page.locator('.language-picker select').count()) throw new Error(`Selector ausente. DOM: ${(await page.locator('body').innerText()).slice(0, 500)}`);
    await page.locator('.language-picker select').selectOption('en');
    await page.getByRole('button', { name: 'Configure', exact: true }).waitFor();
    assert.equal(await page.evaluate(() => localStorage.getItem('wansim-locale')), 'en');
    await page.locator('.language-picker select').selectOption('pt');
    await page.getByRole('button', { name: 'Operação', exact: true }).waitFor();
    assert.equal(await page.evaluate(() => document.documentElement.lang), 'pt-BR');
    await page.locator('.language-picker select').selectOption('es');
    await page.getByRole('button', { name: 'Escenarios', exact: true }).click();
    await page.getByLabel('Interfaz', { exact: true }).selectOption('ens192');
    await page.getByRole('button', { name: 'Guardar escenario' }).click();
    await page.getByRole('button', { name: 'Iniciar', exact: true }).click();
    await page.getByText(/En ejecución · dry-run/).waitFor();
    await page.getByRole('button', { name: 'Cancelar', exact: true }).click();
    await page.getByText(/Cancelado · dry-run/).waitFor();
    await page.getByRole('button', { name: /Recuperación/ }).click();
    await page.getByText('Snapshots verificados').waitFor();
    await page.getByText('Verificado', { exact: true }).waitFor();
    await page.getByText('SHA-256 válido', { exact: true }).waitFor();
    assert.match(await page.locator('.recovery-grid').innerText(), /Verificado/);
    assert.match(await page.locator('.recovery-grid').innerText(), /wansim-2\.0\.8-prestable\.tar\.gz/);
    await page.getByRole('button', { name: /Doctor/ }).click();
    await page.getByRole('heading', { name: 'Doctor' }).waitFor();
    await page.getByText('Integridad SQLite').waitFor();
    assert.match(await page.locator('.doctor-layout').innerText(), /Integridad SQLite/);
    await page.getByRole('button', { name: /Acceso/ }).click();
    await page.getByRole('heading', { name: 'Nuevo usuario' }).waitFor();
    await page.getByText('bootstrap-admin', { exact: true }).first().waitFor();
    await page.getByText('recovery.restore', { exact: true }).waitFor();
    assert.match(await page.locator('.access-grid').innerText(), /bootstrap-admin/);
    assert.match(await page.locator('.access-grid').innerText(), /recovery.restore/);
    await page.getByRole('button', { name: /Sistema/ }).click();
    await page.getByRole('heading', { name: 'Actualizaciones' }).waitFor();
    const githubToken = page.getByLabel('Token de GitHub', { exact: true });
    assert.equal(await githubToken.getAttribute('type'), 'password');
    await githubToken.fill('fixture_github_pat_read_only');
    await page.getByRole('button', { name: 'Guardar token' }).click();
    await page.getByText('Token de GitHub validado y guardado.').waitFor();
    assert.equal(await githubToken.inputValue(), '');
    await page.getByRole('button', { name: 'Buscar versiones' }).click();
    await page.locator('.release-status dd').getByText('v5.0.0', { exact: true }).first().waitFor();
    await page.getByText('Versión recomendable', { exact: true }).waitFor();
    await page.getByText('RECOMENDADA PARA PRODUCCIÓN', { exact: true }).waitFor();
    await page.getByRole('button', { name: 'Eliminar token' }).click();
    await page.getByText('Token de GitHub eliminado.').waitFor();
    await page.getByText('Emilio Abundis', { exact: true }).waitFor();
    await page.getByRole('button', { name: /HTTPS/ }).click();
    await page.getByRole('heading', { name: 'Certificado HTTPS' }).waitFor();
    await page.getByText('Certificado instalado', { exact: true }).waitFor();
    fs.mkdirSync('test-results', { recursive: true });
    await page.screenshot({ path: 'test-results/v4-tls-desktop.png', fullPage: true });
    await page.getByRole('button', { name: /Apariencia/ }).click();
    await page.getByRole('heading', { name: 'Personalización' }).waitFor();
    await page.getByText('RYUZ WAN SIM - Panel de Control', { exact: true }).first().waitFor();
    await page.screenshot({ path: 'test-results/v4-appearance-desktop.png', fullPage: true });
    await page.getByRole('button', { name: /Telegram/ }).click();
    await page.getByText('Polling automático', { exact: true }).waitFor();
    await page.getByText('Ubuntu NOC', { exact: true }).waitFor();
    await page.getByRole('button', { name: /Operación/ }).click();
    await page.getByText('APPLIED', { exact: true }).waitFor();
    await page.getByText('14.75 Mbps actuales', { exact: true }).waitFor();
    await page.getByLabel('Acción para ens192').waitFor();
    await page.getByRole('button', { name: /Tiempo real/ }).click();
    await page.getByRole('heading', { name: 'Telemetría en tiempo real' }).waitFor();
    await page.getByRole('heading', { name: 'Foco de interfaces' }).waitFor();
    await page.locator('.interface-focus-list input[type="checkbox"]').waitFor();
    await page.getByText('Enlaces degradados', { exact: true }).first().waitFor();
    await page.screenshot({ path: 'test-results/v4-realtime-desktop.png', fullPage: true });
    await page.getByRole('button', { name: /PCAP/ }).click();
    await page.getByRole('heading', { name: 'Nueva captura PCAP' }).waitFor();
    await page.getByText('Retención: 7 días', { exact: true }).waitFor();
    await page.screenshot({ path: 'test-results/v4-pcap-desktop.png', fullPage: true });
    await page.getByRole('button', { name: /Topología/ }).click();
    await page.getByRole('heading', { name: 'Configuración actual' }).waitFor();
    await page.getByText('Laboratorio activo', { exact: true }).first().waitFor();
    await page.getByRole('button', { name: /Configurar/ }).click();
    await page.getByTitle('Ocultar Borrador de sucursal').waitFor();
    await page.getByTitle('Eliminar Borrador de sucursal').waitFor();
    await page.locator('.topology-preview').getByRole('button', { name: 'Vista humana' }).click();
    await page.getByText('Engine / L3', { exact: true }).waitFor();
    await page.screenshot({ path: 'test-results/v4-configurations-desktop.png', fullPage: true });
    await page.getByRole('button', { name: /Topología/ }).click();
    await page.screenshot({ path: 'test-results/v2-admin-desktop.png', fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'La vista móvil no debe crear desplazamiento horizontal global.');
    await page.getByRole('button', { name: /Sistema/ }).click();
    await page.getByRole('heading', { name: 'Actualizaciones' }).waitFor();
    const donation = page.getByRole('link', { name: 'Donar a WAN_SIM' });
    assert.equal(await donation.getAttribute('href'), 'https://github.com/sponsors/Ryuz-crypto');
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'El panel de sistema debe conservarse dentro de la vista móvil.');
    await page.screenshot({ path: 'test-results/v2-admin-mobile.png', fullPage: true });
    assert.deepEqual(errors, []);
    console.log('ReactUI V4.2: topology views, focused telemetry, release guidance and prior controls passed.');
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });

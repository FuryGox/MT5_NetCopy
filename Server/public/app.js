'use strict';

(() => {
  const state = {
    user: null,
    devices: [],
    trades: [],
    ws: null
  };

  // Views & Auth elements
  const authView = document.getElementById('auth-view');
  const dashboardView = document.getElementById('dashboard-view');
  const authStatus = document.getElementById('auth-status');
  const dashStatus = document.getElementById('dash-status');
  const tabLogin = document.getElementById('tab-login');
  const tabRegister = document.getElementById('tab-register');
  const panelLogin = document.getElementById('panel-login');
  const panelRegister = document.getElementById('panel-register');
  const loginForm = document.getElementById('login-form');
  const registerForm = document.getElementById('register-form');

  // Dashboard elements
  const wsPill = document.getElementById('ws-pill');
  const userBadge = document.getElementById('user-badge');
  const logoutBtn = document.getElementById('logout-btn');
  const devicesTbody = document.getElementById('devices-tbody');
  const devicesEmpty = document.getElementById('devices-empty');
  const tradesTbody = document.getElementById('trades-tbody');
  const tradesEmpty = document.getElementById('trades-empty');

  // Dialogs
  const deviceDialog = document.getElementById('device-dialog');
  const deviceDialogTitle = document.getElementById('device-dialog-title');
  const deviceForm = document.getElementById('device-form');
  const deviceFormError = document.getElementById('device-form-error');
  const devRoleSelect = document.getElementById('dev-role');
  const slaveOptions = document.getElementById('slave-options');
  const devHostSelect = document.getElementById('dev-host');
  const deleteDialog = document.getElementById('delete-dialog');
  const deleteDeviceName = document.getElementById('delete-device-name');
  const simulateDialog = document.getElementById('simulate-dialog');
  const simulateForm = document.getElementById('simulate-form');
  const simulateError = document.getElementById('simulate-error');
  const simHostSelect = document.getElementById('sim-host');

  // Fallback for browsers without <dialog closedby="any">
  if (!('closedBy' in HTMLDialogElement.prototype)) {
    const outside = (e, dialog) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
      let pressedOutside = false;
      dialog.addEventListener('pointerdown', (e) => { pressedOutside = outside(e, dialog); });
      dialog.addEventListener('pointerup', (e) => {
        if (pressedOutside && outside(e, dialog)) dialog.close();
      });
    }
  }

  function showBanner(el, message, type = 'success') {
    el.textContent = message;
    el.className = `status-banner ${type}`;
    el.hidden = false;
  }

  function hideBanner(el) {
    el.hidden = true;
    el.textContent = '';
  }

  async function api(url, options = {}) {
    const res = await fetch(url, {
      headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
      ...options
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  }

  // Password visibility toggles
  document.querySelectorAll('.toggle-pw').forEach((btn) => {
    btn.addEventListener('click', () => {
      const input = document.getElementById(btn.dataset.target);
      const showing = input.type === 'text';
      input.type = showing ? 'password' : 'text';
      btn.setAttribute('aria-pressed', String(!showing));
      btn.setAttribute('aria-label', showing ? 'Show password' : 'Hide password');
      btn.textContent = showing ? 'Show' : 'Hide';
    });
  });

  // Auth tab switching
  function switchAuthTab(mode) {
    const isLogin = mode === 'login';
    tabLogin.classList.toggle('active', isLogin);
    tabRegister.classList.toggle('active', !isLogin);
    tabLogin.setAttribute('aria-selected', String(isLogin));
    tabRegister.setAttribute('aria-selected', String(!isLogin));
    panelLogin.hidden = !isLogin;
    panelRegister.hidden = isLogin;
    hideBanner(authStatus);
  }

  tabLogin.addEventListener('click', () => switchAuthTab('login'));
  tabRegister.addEventListener('click', () => switchAuthTab('register'));

  // Login submit
  loginForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    hideBanner(authStatus);
    if (!loginForm.reportValidity()) return;

    const btn = loginForm.querySelector('button[type="submit"]');
    btn.disabled = true;
    try {
      const payload = Object.fromEntries(new FormData(loginForm).entries());
      const { user } = await api('/api/auth/login', {
        method: 'POST',
        body: JSON.stringify(payload)
      });
      enterDashboard(user);
    } catch (err) {
      showBanner(authStatus, err.message, 'error');
    } finally {
      btn.disabled = false;
    }
  });

  // Register submit
  registerForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    hideBanner(authStatus);
    if (!registerForm.reportValidity()) return;

    const btn = registerForm.querySelector('button[type="submit"]');
    btn.disabled = true;
    try {
      const payload = Object.fromEntries(new FormData(registerForm).entries());
      const { user } = await api('/api/auth/register', {
        method: 'POST',
        body: JSON.stringify(payload)
      });
      enterDashboard(user);
    } catch (err) {
      showBanner(authStatus, err.message, 'error');
    } finally {
      btn.disabled = false;
    }
  });

  logoutBtn.addEventListener('click', async () => {
    await api('/api/auth/logout', { method: 'POST' }).catch(() => {});
    if (state.ws) {
      state.ws.close();
      state.ws = null;
    }
    state.user = null;
    dashboardView.hidden = true;
    authView.hidden = false;
    loginForm.reset();
  });

  // WebSocket live updates
  function connectDashboardWs() {
    if (state.ws) state.ws.close();
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const wsUrl = `${proto}//${location.host}/ws?ui=1`;
    document.getElementById('ws-url-preview').textContent = `${proto}//${location.host}/ws?token=YOUR_DEVICE_TOKEN`;
    document.getElementById('http-signal-preview').textContent = `POST ${location.origin}/api/copy/signal`;

    const ws = new WebSocket(wsUrl);
    state.ws = ws;

    ws.addEventListener('open', () => {
      wsPill.textContent = 'Live Relay Connected';
      wsPill.className = 'pill pill-online';
    });

    ws.addEventListener('close', () => {
      wsPill.textContent = 'Relay Disconnected';
      wsPill.className = 'pill pill-offline';
    });

    ws.addEventListener('message', (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === 'DEVICE_STATUS') {
          const dev = state.devices.find((d) => d.id === msg.device_id);
          if (dev) {
            dev.is_online = msg.is_online;
            renderDevices();
          }
        } else if (msg.type === 'SIGNAL_CREATED' || msg.type === 'DELIVERY_UPDATED') {
          loadTrades();
        }
      } catch {
        // Ignore malformed messages
      }
    });
  }

  async function enterDashboard(user) {
    state.user = user;
    userBadge.textContent = `${user.name} (${user.email})`;
    authView.hidden = true;
    dashboardView.hidden = false;
    hideBanner(dashStatus);
    connectDashboardWs();
    await Promise.all([loadDevices(), loadTrades()]);
  }

  async function loadDevices() {
    const { devices } = await api('/api/devices');
    state.devices = devices;
    renderDevices();
  }

  async function loadTrades() {
    const { trades } = await api('/api/trades');
    state.trades = trades;
    renderTrades();
  }

  function renderStats() {
    const hosts = state.devices.filter((d) => d.role === 'host').length;
    const slaves = state.devices.filter((d) => d.role === 'slave').length;
    document.getElementById('stat-total').textContent = String(state.devices.length);
    document.getElementById('stat-hosts').textContent = String(hosts);
    document.getElementById('stat-slaves').textContent = String(slaves);
    document.getElementById('stat-signals').textContent = String(state.trades.length);
  }

  function createEl(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function renderDevices() {
    renderStats();
    devicesTbody.innerHTML = '';
    devicesEmpty.hidden = state.devices.length > 0;

    for (const dev of state.devices) {
      const tr = document.createElement('tr');

      const th = createEl('th', null, dev.name);
      tr.appendChild(th);

      const tdRole = document.createElement('td');
      tdRole.appendChild(createEl('span', `pill ${dev.role === 'host' ? 'pill-host' : 'pill-slave'}`, dev.role.toUpperCase()));
      tr.appendChild(tdRole);

      const acctText = [dev.account_number || '—', dev.broker || 'No broker'].join(' • ');
      tr.appendChild(createEl('td', null, acctText));

      const riskText = dev.role === 'host'
        ? 'Master source'
        : `${dev.host_name ? `Host: ${dev.host_name}` : 'Unlinked'} • ${dev.lot_multiplier}x (max ${dev.max_lot})${dev.reverse_copy ? ' • REV' : ''}`;
      tr.appendChild(createEl('td', null, riskText));

      const tdStatus = document.createElement('td');
      const onlinePill = createEl('span', `pill ${dev.is_online ? 'pill-online' : 'pill-offline'}`, dev.is_online ? 'Online' : 'Offline');
      tdStatus.appendChild(onlinePill);
      if (!dev.is_active) {
        tdStatus.appendChild(document.createTextNode(' '));
        tdStatus.appendChild(createEl('span', 'pill pill-paused', 'Paused'));
      }
      tr.appendChild(tdStatus);

      const tdActions = document.createElement('td');
      const group = createEl('div', 'action-group');

      const copyBtn = createEl('button', 'btn btn-secondary btn-sm', 'Copy Token');
      copyBtn.type = 'button';
      copyBtn.addEventListener('click', async () => {
        await navigator.clipboard.writeText(dev.device_token).catch(() => {});
        showBanner(dashStatus, `Token for "${dev.name}" copied: ${dev.device_token}`, 'success');
      });

      const editBtn = createEl('button', 'btn btn-ghost btn-sm', 'Edit');
      editBtn.type = 'button';
      editBtn.addEventListener('click', () => openDeviceDialog(dev));

      const delBtn = createEl('button', 'btn btn-danger btn-sm', 'Delete');
      delBtn.type = 'button';
      delBtn.addEventListener('click', () => openDeleteDialog(dev));

      group.append(copyBtn, editBtn, delBtn);
      tdActions.appendChild(group);
      tr.appendChild(tdActions);

      devicesTbody.appendChild(tr);
    }
  }

  function renderTrades() {
    renderStats();
    tradesTbody.innerHTML = '';
    tradesEmpty.hidden = state.trades.length > 0;

    for (const sig of state.trades) {
      const tr = document.createElement('tr');
      tr.appendChild(createEl('th', null, `#${sig.ticket} (${sig.action})`));
      tr.appendChild(createEl('td', null, sig.host_name || `Host #${sig.host_device_id}`));
      tr.appendChild(createEl('td', null, `${sig.order_type} ${sig.volume} ${sig.symbol}`));

      const delivSummary = sig.deliveries?.length
        ? sig.deliveries.map((d) => `${d.slave_name}: ${d.status} (${d.adjusted_volume})`).join(', ')
        : 'No active slaves';
      tr.appendChild(createEl('td', null, delivSummary));
      tr.appendChild(createEl('td', null, sig.created_at));
      tradesTbody.appendChild(tr);
    }
  }

  // Device Add / Edit Dialog
  function populateHostSelect(selectEl, excludeId = null) {
    const hosts = state.devices.filter((d) => d.role === 'host' && d.id !== excludeId);
    selectEl.innerHTML = '<option value="">-- Select Host --</option>';
    for (const h of hosts) {
      const opt = document.createElement('option');
      opt.value = String(h.id);
      opt.textContent = `${h.name}${h.account_number ? ` (#${h.account_number})` : ''}`;
      selectEl.appendChild(opt);
    }
  }

  function syncRoleVisibility() {
    slaveOptions.hidden = devRoleSelect.value !== 'slave';
  }
  devRoleSelect.addEventListener('change', syncRoleVisibility);

  function openDeviceDialog(device = null) {
    deviceForm.reset();
    deviceFormError.hidden = true;
    populateHostSelect(devHostSelect, device?.id || null);

    if (device) {
      deviceDialogTitle.textContent = `Edit Device: ${device.name}`;
      document.getElementById('dev-id').value = String(device.id);
      document.getElementById('dev-name').value = device.name;
      devRoleSelect.value = device.role;
      document.getElementById('dev-account').value = device.account_number || '';
      document.getElementById('dev-broker').value = device.broker || '';
      devHostSelect.value = device.host_device_id ? String(device.host_device_id) : '';
      document.getElementById('dev-multiplier').value = String(device.lot_multiplier);
      document.getElementById('dev-maxlot').value = String(device.max_lot);
      document.getElementById('dev-prefix').value = device.symbol_prefix || '';
      document.getElementById('dev-suffix').value = device.symbol_suffix || '';
      document.getElementById('dev-reverse').checked = Boolean(device.reverse_copy);
      document.getElementById('dev-active').checked = Boolean(device.is_active);
    } else {
      deviceDialogTitle.textContent = 'Add Trade Device';
      document.getElementById('dev-id').value = '';
      devRoleSelect.value = 'host';
      document.getElementById('dev-active').checked = true;
    }

    syncRoleVisibility();
    deviceDialog.showModal();
  }

  document.getElementById('add-device-btn').addEventListener('click', () => openDeviceDialog(null));
  document.getElementById('device-cancel-btn').addEventListener('click', () => deviceDialog.close('cancel'));

  deviceDialog.addEventListener('close', () => {
    deviceDialog.returnValue = '';
  });

  deviceForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    deviceFormError.hidden = true;
    if (!deviceForm.reportValidity()) return;

    const id = document.getElementById('dev-id').value;
    const payload = {
      name: document.getElementById('dev-name').value.trim(),
      role: devRoleSelect.value,
      account_number: document.getElementById('dev-account').value.trim(),
      broker: document.getElementById('dev-broker').value.trim(),
      host_device_id: devHostSelect.value ? Number(devHostSelect.value) : null,
      lot_multiplier: Number(document.getElementById('dev-multiplier').value || 1),
      max_lot: Number(document.getElementById('dev-maxlot').value || 100),
      symbol_prefix: document.getElementById('dev-prefix').value.trim(),
      symbol_suffix: document.getElementById('dev-suffix').value.trim(),
      reverse_copy: document.getElementById('dev-reverse').checked,
      is_active: document.getElementById('dev-active').checked
    };

    try {
      if (id) {
        await api(`/api/devices/${id}`, { method: 'PATCH', body: JSON.stringify(payload) });
        showBanner(dashStatus, `Updated device "${payload.name}".`, 'success');
      } else {
        await api('/api/devices', { method: 'POST', body: JSON.stringify(payload) });
        showBanner(dashStatus, `Added device "${payload.name}".`, 'success');
      }
      deviceDialog.close('saved');
      await loadDevices();
    } catch (err) {
      deviceFormError.textContent = err.message;
      deviceFormError.hidden = false;
    }
  });

  // Delete Confirmation Dialog
  let pendingDeleteDevice = null;
  function openDeleteDialog(device) {
    pendingDeleteDevice = device;
    deleteDeviceName.textContent = device.name;
    deleteDialog.showModal();
  }

  deleteDialog.addEventListener('close', async () => {
    const action = deleteDialog.returnValue;
    deleteDialog.returnValue = '';
    if (action === 'delete' && pendingDeleteDevice) {
      try {
        await api(`/api/devices/${pendingDeleteDevice.id}`, { method: 'DELETE' });
        showBanner(dashStatus, `Deleted device "${pendingDeleteDevice.name}".`, 'success');
        await loadDevices();
      } catch (err) {
        showBanner(dashStatus, err.message, 'error');
      }
    }
    pendingDeleteDevice = null;
  });

  // Simulate Trade Dialog
  document.getElementById('simulate-open-btn').addEventListener('click', () => {
    simulateError.hidden = true;
    const hosts = state.devices.filter((d) => d.role === 'host' && d.is_active);
    simHostSelect.innerHTML = '';
    if (hosts.length === 0) {
      showBanner(dashStatus, 'Create an active Host device first to simulate a trade signal.', 'error');
      return;
    }
    for (const h of hosts) {
      const opt = document.createElement('option');
      opt.value = String(h.id);
      opt.textContent = h.name;
      simHostSelect.appendChild(opt);
    }
    simulateDialog.showModal();
  });

  document.getElementById('simulate-cancel-btn').addEventListener('click', () => simulateDialog.close('cancel'));
  simulateDialog.addEventListener('close', () => { simulateDialog.returnValue = ''; });

  simulateForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    simulateError.hidden = true;
    try {
      const payload = {
        host_device_id: Number(simHostSelect.value),
        action: document.getElementById('sim-action').value,
        ticket: String(Math.floor(100000 + Math.random() * 900000)),
        symbol: document.getElementById('sim-symbol').value.trim().toUpperCase(),
        order_type: document.getElementById('sim-type').value,
        volume: Number(document.getElementById('sim-volume').value),
        price: Number(document.getElementById('sim-price').value || 0)
      };
      const res = await api('/api/trades/simulate', { method: 'POST', body: JSON.stringify(payload) });
      simulateDialog.close('sent');
      showBanner(dashStatus, `Signal #${res.signal.ticket} relayed to ${res.deliveries.length} slave(s).`, 'success');
      await loadTrades();
    } catch (err) {
      simulateError.textContent = err.message;
      simulateError.hidden = false;
    }
  });

  document.getElementById('refresh-trades-btn').addEventListener('click', loadTrades);

  // Bootstrap session
  (async () => {
    try {
      const { user } = await api('/api/auth/me');
      await enterDashboard(user);
    } catch {
      authView.hidden = false;
    }
  })();
})();

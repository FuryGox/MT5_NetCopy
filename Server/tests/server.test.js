'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { WebSocket } = require('ws');
const { createApp } = require('../src/server');

async function startTestServer() {
  const { server, db } = createApp({ dbPath: ':memory:' });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const { port } = server.address();
  const baseUrl = `http://127.0.0.1:${port}`;
  const wsUrl = `ws://127.0.0.1:${port}/ws`;
  return {
    baseUrl,
    wsUrl,
    close: async () => {
      await new Promise((resolve) => server.close(resolve));
      db.close();
    }
  };
}

test('Account registration, login, device CRUD, and remote Host->Slave copy trading', async (t) => {
  const srv = await startTestServer();
  t.after(() => srv.close());

  // 1. Web UI served
  const htmlRes = await fetch(`${srv.baseUrl}/`);
  assert.equal(htmlRes.status, 200);
  const htmlText = await htmlRes.text();
  assert.match(htmlText, /MT5Copy Server/);

  // 2. Create Account
  const regRes = await fetch(`${srv.baseUrl}/api/auth/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      name: 'Alice Trader',
      email: 'alice@example.com',
      password: 'Password123!'
    })
  });
  assert.equal(regRes.status, 201);
  const regData = await regRes.json();
  assert.equal(regData.user.email, 'alice@example.com');
  assert.ok(regData.token);

  // 3. Login
  const loginRes = await fetch(`${srv.baseUrl}/api/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      email: 'alice@example.com',
      password: 'Password123!'
    })
  });
  assert.equal(loginRes.status, 200);
  const { token: sessionToken } = await loginRes.json();
  const authHeaders = {
    'Content-Type': 'application/json',
    Authorization: `Bearer ${sessionToken}`
  };

  // 4. Add Host Device
  const addHostRes = await fetch(`${srv.baseUrl}/api/devices`, {
    method: 'POST',
    headers: authHeaders,
    body: JSON.stringify({
      name: 'Master London VPS',
      role: 'host',
      account_number: '10001',
      broker: 'ICMarkets'
    })
  });
  assert.equal(addHostRes.status, 201);
  const { device: hostDev } = await addHostRes.json();
  assert.equal(hostDev.role, 'host');
  assert.ok(hostDev.device_token.startsWith('dev_'));

  // 5. Add Slave Device linked to Host
  const addSlaveRes = await fetch(`${srv.baseUrl}/api/devices`, {
    method: 'POST',
    headers: authHeaders,
    body: JSON.stringify({
      name: 'Slave Tokyo',
      role: 'slave',
      account_number: '20002',
      broker: 'Pepperstone',
      host_device_id: hostDev.id,
      lot_multiplier: 2.0,
      symbol_suffix: '.pro',
      reverse_copy: true
    })
  });
  assert.equal(addSlaveRes.status, 201);
  const { device: slaveDev } = await addSlaveRes.json();
  assert.equal(slaveDev.host_device_id, hostDev.id);

  // 6. Edit Slave Device
  const editRes = await fetch(`${srv.baseUrl}/api/devices/${slaveDev.id}`, {
    method: 'PATCH',
    headers: authHeaders,
    body: JSON.stringify({ lot_multiplier: 1.5 })
  });
  assert.equal(editRes.status, 200);
  const { device: editedSlave } = await editRes.json();
  assert.equal(editedSlave.lot_multiplier, 1.5);

  // 7. Remote WebSocket Copy Trade (Host -> Server -> Slave)
  const hostWs = new WebSocket(`${srv.wsUrl}?token=${hostDev.device_token}`);
  const slaveWs = new WebSocket(`${srv.wsUrl}?token=${slaveDev.device_token}`);

  await Promise.all([
    new Promise((resolve) => hostWs.once('message', resolve)),
    new Promise((resolve) => slaveWs.once('message', resolve))
  ]);

  const slaveReceived = new Promise((resolve) => {
    slaveWs.on('message', (raw) => {
      const msg = JSON.parse(String(raw));
      if (msg.type === 'TRADE_SIGNAL') resolve(msg);
    });
  });

  hostWs.send(JSON.stringify({
    type: 'TRADE_SIGNAL',
    action: 'OPEN',
    ticket: '998877',
    symbol: 'EURUSD',
    order_type: 'BUY',
    volume: 0.2,
    price: 1.085
  }));

  const relayed = await slaveReceived;
  assert.equal(relayed.symbol, 'EURUSD.pro');
  assert.equal(relayed.volume, 0.3); // 0.2 * 1.5
  assert.equal(relayed.order_type, 'SELL'); // reverse_copy = true

  // Slave ACK via WebSocket
  const ackRecorded = new Promise((resolve) => {
    slaveWs.on('message', (raw) => {
      const msg = JSON.parse(String(raw));
      if (msg.type === 'ACK_RECORDED') resolve(msg);
    });
  });
  slaveWs.send(JSON.stringify({
    type: 'ACK',
    delivery_id: relayed.delivery_id,
    status: 'executed',
    slave_ticket: '554433'
  }));
  const ackRes = await ackRecorded;
  assert.equal(ackRes.ok, true);

  await Promise.all([
    new Promise((resolve) => hostWs.once('close', resolve)),
    new Promise((resolve) => slaveWs.once('close', resolve)),
    (hostWs.close(), slaveWs.close(), Promise.resolve())
  ]);
  await new Promise((r) => setTimeout(r, 25));

  // 8. HTTP Fallback: Host POST /api/copy/signal -> Slave GET /api/copy/poll
  const sigRes = await fetch(`${srv.baseUrl}/api/copy/signal`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-Device-Token': hostDev.device_token
    },
    body: JSON.stringify({
      action: 'CLOSE',
      ticket: '998877',
      symbol: 'EURUSD',
      order_type: 'BUY',
      volume: 0.2
    })
  });
  assert.equal(sigRes.status, 201);

  const pollRes = await fetch(`${srv.baseUrl}/api/copy/poll`, {
    headers: { 'X-Device-Token': slaveDev.device_token }
  });
  assert.equal(pollRes.status, 200);
  const pollData = await pollRes.json();
  assert.equal(pollData.signals.length, 1);
  assert.equal(pollData.signals[0].action, 'CLOSE');

  // 9. Delete Device
  const delRes = await fetch(`${srv.baseUrl}/api/devices/${slaveDev.id}`, {
    method: 'DELETE',
    headers: authHeaders
  });
  assert.equal(delRes.status, 200);

  const listRes = await fetch(`${srv.baseUrl}/api/devices`, { headers: authHeaders });
  const listData = await listRes.json();
  assert.equal(listData.devices.length, 1);
});

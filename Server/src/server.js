'use strict';

const http = require('node:http');
const path = require('node:path');
const express = require('express');
const { initDb } = require('./db');
const {
  SESSION_COOKIE,
  SESSION_TTL_MS,
  hashPassword,
  verifyPassword,
  generateToken,
  createSession,
  getAuthenticatedUser,
  requireAuth
} = require('./auth');
const { createCopyRelay } = require('./copyRelay');

/**
 * Create the Express app + HTTP server + WebSocket relay.
 * @param {{ dbPath?: string }} [options]
 */
function createApp(options = {}) {
  const db = initDb(options.dbPath);
  const relay = createCopyRelay(db);
  const app = express();

  app.use(express.json({ limit: '256kb' }));
  app.use(express.static(path.join(__dirname, '..', 'public')));

  function setSessionCookie(res, sessionId) {
    res.cookie(SESSION_COOKIE, sessionId, {
      httpOnly: true,
      sameSite: 'lax',
      path: '/',
      maxAge: SESSION_TTL_MS
    });
  }

  function formatDeviceRow(row) {
    const seenRecently = row.last_seen_at
      ? Date.now() - new Date(row.last_seen_at + 'Z').getTime() < 60_000
      : false;
    return {
      ...row,
      reverse_copy: Boolean(row.reverse_copy),
      is_active: Boolean(row.is_active),
      is_online: relay.isDeviceWsOnline(row.id) || seenRecently
    };
  }

  // --- Auth Routes ---

  app.post('/api/auth/register', (req, res) => {
    const name = String(req.body?.name || '').trim();
    const email = String(req.body?.email || '').trim().toLowerCase();
    const password = String(req.body?.password || '');

    if (!name || name.length < 2) {
      return res.status(400).json({ error: 'Name must be at least 2 characters.' });
    }
    if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      return res.status(400).json({ error: 'Please enter a valid email address.' });
    }
    if (password.length < 8) {
      return res.status(400).json({ error: 'Password must be at least 8 characters.' });
    }

    const existing = db.prepare('SELECT id FROM users WHERE email = ?').get(email);
    if (existing) {
      return res.status(409).json({ error: 'An account with this email already exists.' });
    }

    const passwordHash = hashPassword(password);
    const result = db.prepare('INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)').run(name, email, passwordHash);
    const userId = Number(result.lastInsertRowid);
    const session = createSession(db, userId);

    setSessionCookie(res, session.id);
    const user = db.prepare('SELECT id, name, email, created_at FROM users WHERE id = ?').get(userId);
    res.status(201).json({ user, token: session.id });
  });

  app.post('/api/auth/login', (req, res) => {
    const email = String(req.body?.email || '').trim().toLowerCase();
    const password = String(req.body?.password || '');

    if (!email || !password) {
      return res.status(400).json({ error: 'Email and password are required.' });
    }

    const userRow = db.prepare('SELECT * FROM users WHERE email = ?').get(email);
    if (!userRow || !verifyPassword(password, userRow.password_hash)) {
      return res.status(401).json({ error: 'Invalid email or password.' });
    }

    const session = createSession(db, userRow.id);
    setSessionCookie(res, session.id);
    res.json({
      user: {
        id: userRow.id,
        name: userRow.name,
        email: userRow.email,
        created_at: userRow.created_at
      },
      token: session.id
    });
  });

  app.post('/api/auth/logout', (req, res) => {
    const user = getAuthenticatedUser(db, req);
    if (user?.sessionId) {
      db.prepare('DELETE FROM sessions WHERE id = ?').run(user.sessionId);
    }
    res.clearCookie(SESSION_COOKIE, { path: '/' });
    res.json({ ok: true });
  });

  app.get('/api/auth/me', requireAuth(db), (req, res) => {
    res.json({ user: req.user });
  });

  // --- Trade Device CRUD Routes ---

  app.get('/api/devices', requireAuth(db), (req, res) => {
    const rows = db.prepare(`
      SELECT d.*, h.name AS host_name
      FROM devices d
      LEFT JOIN devices h ON h.id = d.host_device_id
      WHERE d.user_id = ?
      ORDER BY d.role ASC, d.created_at DESC
    `).all(req.user.id);

    res.json({ devices: rows.map(formatDeviceRow) });
  });

  app.post('/api/devices', requireAuth(db), (req, res) => {
    const name = String(req.body?.name || '').trim();
    const role = String(req.body?.role || '').toLowerCase();
    const accountNumber = String(req.body?.account_number || '').trim();
    const broker = String(req.body?.broker || '').trim();
    const hostDeviceId = req.body?.host_device_id ? Number(req.body.host_device_id) : null;
    const lotMultiplier = req.body?.lot_multiplier !== undefined ? Number(req.body.lot_multiplier) : 1.0;
    const maxLot = req.body?.max_lot !== undefined ? Number(req.body.max_lot) : 100.0;
    const reverseCopy = req.body?.reverse_copy ? 1 : 0;
    const symbolPrefix = String(req.body?.symbol_prefix || '').trim();
    const symbolSuffix = String(req.body?.symbol_suffix || '').trim();
    const isActive = req.body?.is_active === false ? 0 : 1;

    if (!name) return res.status(400).json({ error: 'Device name is required.' });
    if (role !== 'host' && role !== 'slave') {
      return res.status(400).json({ error: 'Role must be host or slave.' });
    }
    if (!Number.isFinite(lotMultiplier) || lotMultiplier <= 0) {
      return res.status(400).json({ error: 'Lot multiplier must be greater than 0.' });
    }
    if (!Number.isFinite(maxLot) || maxLot <= 0) {
      return res.status(400).json({ error: 'Max lot must be greater than 0.' });
    }

    let validatedHostId = null;
    if (role === 'slave' && hostDeviceId) {
      const host = db.prepare("SELECT id FROM devices WHERE id = ? AND user_id = ? AND role = 'host'").get(hostDeviceId, req.user.id);
      if (!host) {
        return res.status(400).json({ error: 'Selected host device was not found.' });
      }
      validatedHostId = host.id;
    }

    const deviceToken = generateToken('dev_', 20);
    const result = db.prepare(`
      INSERT INTO devices (
        user_id, name, role, device_token, account_number, broker,
        host_device_id, lot_multiplier, max_lot, reverse_copy,
        symbol_prefix, symbol_suffix, is_active
      ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    `).run(
      req.user.id, name, role, deviceToken, accountNumber, broker,
      validatedHostId, lotMultiplier, maxLot, reverseCopy,
      symbolPrefix, symbolSuffix, isActive
    );

    const created = db.prepare(`
      SELECT d.*, h.name AS host_name
      FROM devices d
      LEFT JOIN devices h ON h.id = d.host_device_id
      WHERE d.id = ?
    `).get(Number(result.lastInsertRowid));

    res.status(201).json({ device: formatDeviceRow(created) });
  });

  app.patch('/api/devices/:id', requireAuth(db), (req, res) => {
    const deviceId = Number(req.params.id);
    const existing = db.prepare('SELECT * FROM devices WHERE id = ? AND user_id = ?').get(deviceId, req.user.id);
    if (!existing) {
      return res.status(404).json({ error: 'Device not found.' });
    }

    const name = req.body?.name !== undefined ? String(req.body.name).trim() : existing.name;
    const role = req.body?.role !== undefined ? String(req.body.role).toLowerCase() : existing.role;
    const accountNumber = req.body?.account_number !== undefined ? String(req.body.account_number).trim() : existing.account_number;
    const broker = req.body?.broker !== undefined ? String(req.body.broker).trim() : existing.broker;
    const lotMultiplier = req.body?.lot_multiplier !== undefined ? Number(req.body.lot_multiplier) : existing.lot_multiplier;
    const maxLot = req.body?.max_lot !== undefined ? Number(req.body.max_lot) : existing.max_lot;
    const reverseCopy = req.body?.reverse_copy !== undefined ? (req.body.reverse_copy ? 1 : 0) : existing.reverse_copy;
    const symbolPrefix = req.body?.symbol_prefix !== undefined ? String(req.body.symbol_prefix).trim() : existing.symbol_prefix;
    const symbolSuffix = req.body?.symbol_suffix !== undefined ? String(req.body.symbol_suffix).trim() : existing.symbol_suffix;
    const isActive = req.body?.is_active !== undefined ? (req.body.is_active ? 1 : 0) : existing.is_active;
    const deviceToken = req.body?.regenerate_token ? generateToken('dev_', 20) : existing.device_token;

    if (!name) return res.status(400).json({ error: 'Device name is required.' });
    if (role !== 'host' && role !== 'slave') return res.status(400).json({ error: 'Role must be host or slave.' });
    if (!Number.isFinite(lotMultiplier) || lotMultiplier <= 0) {
      return res.status(400).json({ error: 'Lot multiplier must be greater than 0.' });
    }
    if (!Number.isFinite(maxLot) || maxLot <= 0) {
      return res.status(400).json({ error: 'Max lot must be greater than 0.' });
    }

    let hostDeviceId = req.body?.host_device_id !== undefined
      ? (req.body.host_device_id ? Number(req.body.host_device_id) : null)
      : existing.host_device_id;

    if (role === 'host') {
      hostDeviceId = null;
    } else if (hostDeviceId) {
      if (hostDeviceId === deviceId) {
        return res.status(400).json({ error: 'A device cannot link to itself.' });
      }
      const host = db.prepare("SELECT id FROM devices WHERE id = ? AND user_id = ? AND role = 'host'").get(hostDeviceId, req.user.id);
      if (!host) {
        return res.status(400).json({ error: 'Selected host device was not found.' });
      }
    }

    db.prepare(`
      UPDATE devices SET
        name = ?, role = ?, device_token = ?, account_number = ?, broker = ?,
        host_device_id = ?, lot_multiplier = ?, max_lot = ?, reverse_copy = ?,
        symbol_prefix = ?, symbol_suffix = ?, is_active = ?, updated_at = datetime('now')
      WHERE id = ? AND user_id = ?
    `).run(
      name, role, deviceToken, accountNumber, broker,
      hostDeviceId, lotMultiplier, maxLot, reverseCopy,
      symbolPrefix, symbolSuffix, isActive,
      deviceId, req.user.id
    );

    const updated = db.prepare(`
      SELECT d.*, h.name AS host_name
      FROM devices d
      LEFT JOIN devices h ON h.id = d.host_device_id
      WHERE d.id = ?
    `).get(deviceId);

    res.json({ device: formatDeviceRow(updated) });
  });

  app.delete('/api/devices/:id', requireAuth(db), (req, res) => {
    const deviceId = Number(req.params.id);
    const existing = db.prepare('SELECT id FROM devices WHERE id = ? AND user_id = ?').get(deviceId, req.user.id);
    if (!existing) {
      return res.status(404).json({ error: 'Device not found.' });
    }

    db.prepare('DELETE FROM devices WHERE id = ? AND user_id = ?').run(deviceId, req.user.id);
    res.json({ ok: true });
  });

  // --- Remote Copy Trading HTTP API (for MT5 WebRequest / remote clients) ---

  function requireDeviceToken(req, res, next) {
    let token = req.headers['x-device-token'] || req.query.token || '';
    if (!token && req.headers.authorization?.startsWith('Bearer ')) {
      token = req.headers.authorization.slice(7).trim();
    }
    if (!token) {
      return res.status(401).json({ error: 'Device token is required.' });
    }
    const device = db.prepare('SELECT * FROM devices WHERE device_token = ?').get(String(token));
    if (!device) {
      return res.status(401).json({ error: 'Invalid device token.' });
    }
    relay.touchDevice(device.id);
    req.device = device;
    next();
  }

  app.post('/api/copy/heartbeat', requireDeviceToken, (req, res) => {
    res.json({
      ok: true,
      device_id: req.device.id,
      role: req.device.role,
      is_active: Boolean(req.device.is_active),
      server_time: new Date().toISOString()
    });
  });

  app.post('/api/copy/signal', requireDeviceToken, (req, res) => {
    if (req.device.role !== 'host') {
      return res.status(403).json({ error: 'Only host devices can publish trade signals.' });
    }
    if (!req.device.is_active) {
      return res.status(403).json({ error: 'Host device is currently paused.' });
    }
    try {
      const result = relay.relayTradeSignal(req.device, req.body || {});
      res.status(201).json(result);
    } catch (err) {
      res.status(400).json({ error: err.message });
    }
  });

  app.get('/api/copy/poll', requireDeviceToken, (req, res) => {
    if (req.device.role !== 'slave') {
      return res.status(403).json({ error: 'Only slave devices can poll for trade signals.' });
    }
    if (!req.device.is_active) {
      return res.json({ signals: [] });
    }

    const pending = db.prepare(`
      SELECT sd.id AS delivery_id, sd.adjusted_volume, sd.adjusted_symbol,
             ts.id AS signal_id, ts.host_device_id, ts.action, ts.ticket,
             ts.order_type, ts.price, ts.sl, ts.tp, ts.comment, ts.created_at,
             hd.name AS host_name
      FROM signal_deliveries sd
      JOIN trade_signals ts ON ts.id = sd.signal_id
      JOIN devices hd ON hd.id = ts.host_device_id
      WHERE sd.slave_device_id = ? AND sd.status = 'pending'
      ORDER BY sd.id ASC
      LIMIT 50
    `).all(req.device.id);

    const markDelivered = db.prepare("UPDATE signal_deliveries SET status = 'delivered', updated_at = datetime('now') WHERE id = ?");
    const signals = pending.map((item) => {
      markDelivered.run(item.delivery_id);
      return {
        delivery_id: item.delivery_id,
        signal_id: item.signal_id,
        host_device_id: item.host_device_id,
        host_name: item.host_name,
        action: item.action,
        ticket: item.ticket,
        symbol: item.adjusted_symbol,
        order_type: req.device.reverse_copy ? relay.flipOrderType(item.order_type) : item.order_type,
        volume: item.adjusted_volume,
        price: item.price,
        sl: item.sl,
        tp: item.tp,
        comment: item.comment,
        created_at: item.created_at
      };
    });

    res.json({ signals });
  });

  app.post('/api/copy/ack', requireDeviceToken, (req, res) => {
    if (req.device.role !== 'slave') {
      return res.status(403).json({ error: 'Only slave devices can acknowledge signals.' });
    }
    const deliveryId = Number(req.body?.delivery_id);
    if (!deliveryId) {
      return res.status(400).json({ error: 'delivery_id is required.' });
    }
    const updated = relay.acknowledgeDelivery(req.device, req.body);
    if (!updated) {
      return res.status(404).json({ error: 'Delivery not found for this slave device.' });
    }
    res.json({ delivery: updated });
  });

  // --- Trade History & UI Simulation ---

  app.get('/api/trades', requireAuth(db), (req, res) => {
    const signals = db.prepare(`
      SELECT ts.*, hd.name AS host_name
      FROM trade_signals ts
      JOIN devices hd ON hd.id = ts.host_device_id
      WHERE ts.user_id = ?
      ORDER BY ts.id DESC
      LIMIT 40
    `).all(req.user.id);

    const getDeliveries = db.prepare(`
      SELECT sd.*, d.name AS slave_name
      FROM signal_deliveries sd
      JOIN devices d ON d.id = sd.slave_device_id
      WHERE sd.signal_id = ?
      ORDER BY sd.id ASC
    `);

    const enriched = signals.map((s) => ({
      ...s,
      deliveries: getDeliveries.all(s.id)
    }));

    res.json({ trades: enriched });
  });

  app.post('/api/trades/simulate', requireAuth(db), (req, res) => {
    const hostId = Number(req.body?.host_device_id);
    const host = db.prepare("SELECT * FROM devices WHERE id = ? AND user_id = ? AND role = 'host'").get(hostId, req.user.id);
    if (!host) {
      return res.status(404).json({ error: 'Host device not found.' });
    }
    if (!host.is_active) {
      return res.status(400).json({ error: 'Host device is paused.' });
    }
    try {
      const result = relay.relayTradeSignal(host, req.body || {});
      res.status(201).json(result);
    } catch (err) {
      res.status(400).json({ error: err.message });
    }
  });

  // SPA fallback to index.html for non-API routes
  app.get('/{*splat}', (req, res, next) => {
    if (req.path.startsWith('/api/')) return next();
    res.sendFile(path.join(__dirname, '..', 'public', 'index.html'));
  });

  const server = http.createServer(app);
  relay.attachWebSocketServer(server);

  return { app, server, db };
}

if (require.main === module) {
  const port = Number(process.env.PORT || 3000);
  const host = process.env.HOST || '0.0.0.0';
  const { server } = createApp();
  server.listen(port, host, () => {
    console.log(`MT5Copy Server listening on http://${host === '0.0.0.0' ? 'localhost' : host}:${port}`);
  });
}

module.exports = { createApp };

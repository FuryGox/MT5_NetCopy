'use strict';

const { WebSocketServer } = require('ws');
const { getAuthenticatedUser } = require('./auth');

const VALID_ACTIONS = new Set(['OPEN', 'MODIFY', 'CLOSE', 'PARTIAL_CLOSE']);

/**
 * Flip order direction when reverse copy is enabled.
 * @param {string} orderType
 * @returns {string}
 */
function flipOrderType(orderType) {
  const map = {
    BUY: 'SELL',
    SELL: 'BUY',
    BUY_LIMIT: 'SELL_LIMIT',
    SELL_LIMIT: 'BUY_LIMIT',
    BUY_STOP: 'SELL_STOP',
    SELL_STOP: 'BUY_STOP'
  };
  return map[orderType] || orderType;
}

/**
 * Round lot size to 2 decimals and clamp between 0.01 and maxLot.
 * @param {number} volume
 * @param {number} multiplier
 * @param {number} maxLot
 * @returns {number}
 */
function computeAdjustedVolume(volume, multiplier, maxLot) {
  const raw = Number(volume) * Number(multiplier);
  const clamped = Math.min(Number(maxLot) || 100, Math.max(0.01, raw));
  return Math.round(clamped * 100) / 100;
}

/**
 * Create a trade relay manager backed by SQLite and WebSockets.
 * @param {import('node:sqlite').DatabaseSync} db
 */
function createCopyRelay(db) {
  /** @type {Map<number, Set<import('ws').WebSocket>>} */
  const deviceSockets = new Map();
  /** @type {Map<number, Set<import('ws').WebSocket>>} */
  const uiSockets = new Map();

  function addSocket(map, key, ws) {
    let set = map.get(key);
    if (!set) {
      set = new Set();
      map.set(key, set);
    }
    set.add(ws);
  }

  function removeSocket(map, key, ws) {
    const set = map.get(key);
    if (!set) return;
    set.delete(ws);
    if (set.size === 0) map.delete(key);
  }

  function sendJson(ws, payload) {
    if (ws.readyState === 1) {
      ws.send(JSON.stringify(payload));
    }
  }

  function broadcastToUi(userId, payload) {
    const set = uiSockets.get(userId);
    if (!set) return;
    for (const ws of set) {
      sendJson(ws, payload);
    }
  }

  function isDeviceWsOnline(deviceId) {
    const set = deviceSockets.get(deviceId);
    return Boolean(set && set.size > 0);
  }

  function touchDevice(deviceId) {
    db.prepare("UPDATE devices SET last_seen_at = datetime('now'), updated_at = datetime('now') WHERE id = ?").run(deviceId);
  }

  /**
   * Persist a trade signal from a host device and fan it out to all active linked slaves.
   * @param {object} hostDevice
   * @param {object} payload
   */
  function relayTradeSignal(hostDevice, payload) {
    const action = String(payload.action || '').toUpperCase();
    if (!VALID_ACTIONS.has(action)) {
      throw new Error('Invalid action. Must be OPEN, MODIFY, CLOSE, or PARTIAL_CLOSE.');
    }

    const ticket = String(payload.ticket || '').trim();
    const symbol = String(payload.symbol || '').trim();
    const orderType = String(payload.order_type || 'BUY').toUpperCase();
    const volume = Number(payload.volume);
    const price = Number(payload.price || 0);
    const sl = Number(payload.sl || 0);
    const tp = Number(payload.tp || 0);
    const comment = String(payload.comment || '').slice(0, 120);

    if (!ticket) throw new Error('ticket is required.');
    if (!symbol) throw new Error('symbol is required.');
    if (!Number.isFinite(volume) || volume <= 0) throw new Error('volume must be a positive number.');

    const insertSignal = db.prepare(`
      INSERT INTO trade_signals (user_id, host_device_id, action, ticket, symbol, order_type, volume, price, sl, tp, comment)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    `);
    const result = insertSignal.run(
      hostDevice.user_id,
      hostDevice.id,
      action,
      ticket,
      symbol,
      orderType,
      volume,
      Number.isFinite(price) ? price : 0,
      Number.isFinite(sl) ? sl : 0,
      Number.isFinite(tp) ? tp : 0,
      comment
    );

    const signalId = Number(result.lastInsertRowid);
    const signal = db.prepare('SELECT * FROM trade_signals WHERE id = ?').get(signalId);

    const slaves = db.prepare(`
      SELECT * FROM devices
      WHERE user_id = ? AND role = 'slave' AND host_device_id = ? AND is_active = 1
    `).all(hostDevice.user_id, hostDevice.id);

    const insertDelivery = db.prepare(`
      INSERT INTO signal_deliveries (signal_id, slave_device_id, status, adjusted_volume, adjusted_symbol)
      VALUES (?, ?, ?, ?, ?)
    `);

    const deliveries = [];
    for (const slave of slaves) {
      const adjustedVolume = computeAdjustedVolume(volume, slave.lot_multiplier, slave.max_lot);
      const adjustedSymbol = `${slave.symbol_prefix || ''}${symbol}${slave.symbol_suffix || ''}`;
      const adjustedOrderType = slave.reverse_copy ? flipOrderType(orderType) : orderType;

      const sockets = deviceSockets.get(slave.id);
      const hasLiveSocket = Boolean(sockets && sockets.size > 0);
      const initialStatus = hasLiveSocket ? 'delivered' : 'pending';

      const delRes = insertDelivery.run(signalId, slave.id, initialStatus, adjustedVolume, adjustedSymbol);
      const deliveryId = Number(delRes.lastInsertRowid);

      const message = {
        type: 'TRADE_SIGNAL',
        delivery_id: deliveryId,
        signal_id: signalId,
        host_device_id: hostDevice.id,
        host_name: hostDevice.name,
        action,
        ticket,
        symbol: adjustedSymbol,
        order_type: adjustedOrderType,
        volume: adjustedVolume,
        price: signal.price,
        sl: signal.sl,
        tp: signal.tp,
        comment: signal.comment,
        created_at: signal.created_at
      };

      if (hasLiveSocket) {
        for (const ws of sockets) {
          sendJson(ws, message);
        }
      }

      deliveries.push({
        id: deliveryId,
        slave_device_id: slave.id,
        slave_name: slave.name,
        status: initialStatus,
        adjusted_volume: adjustedVolume,
        adjusted_symbol: adjustedSymbol,
        adjusted_order_type: adjustedOrderType
      });
    }

    broadcastToUi(hostDevice.user_id, {
      type: 'SIGNAL_CREATED',
      signal: { ...signal, host_name: hostDevice.name },
      deliveries
    });

    return { signal, deliveries };
  }

  /**
   * Update delivery status from a slave ACK (via HTTP or WebSocket).
   */
  function acknowledgeDelivery(slaveDevice, { delivery_id, status, slave_ticket = '', error_message = '' }) {
    const nextStatus = status === 'failed' ? 'failed' : 'executed';
    const row = db.prepare(`
      SELECT sd.*, ts.user_id
      FROM signal_deliveries sd
      JOIN trade_signals ts ON ts.id = sd.signal_id
      WHERE sd.id = ? AND sd.slave_device_id = ?
    `).get(Number(delivery_id), slaveDevice.id);

    if (!row) return null;

    db.prepare(`
      UPDATE signal_deliveries
      SET status = ?, slave_ticket = ?, error_message = ?, updated_at = datetime('now')
      WHERE id = ?
    `).run(nextStatus, String(slave_ticket || ''), String(error_message || '').slice(0, 200), row.id);

    const updated = db.prepare('SELECT * FROM signal_deliveries WHERE id = ?').get(row.id);
    broadcastToUi(row.user_id, {
      type: 'DELIVERY_UPDATED',
      delivery: { ...updated, slave_name: slaveDevice.name }
    });
    return updated;
  }

  /**
   * Attach WebSocket server on /ws for remote Host/Slave devices and live Web UI updates.
   * @param {import('node:http').Server} httpServer
   */
  function attachWebSocketServer(httpServer) {
    const wss = new WebSocketServer({ server: httpServer, path: '/ws' });

    wss.on('connection', (ws, req) => {
      const url = new URL(req.url, `http://${req.headers.host || 'localhost'}`);
      const isUi = url.searchParams.get('ui') === '1';

      if (isUi) {
        const user = getAuthenticatedUser(db, req);
        if (!user) {
          ws.close(4001, 'Unauthorized');
          return;
        }
        addSocket(uiSockets, user.id, ws);
        sendJson(ws, { type: 'CONNECTED', mode: 'ui', user_id: user.id });
        ws.on('close', () => removeSocket(uiSockets, user.id, ws));
        return;
      }

      // Device WebSocket mode: token via query ?token= or Authorization: Bearer
      let token = url.searchParams.get('token') || '';
      if (!token && req.headers.authorization?.startsWith('Bearer ')) {
        token = req.headers.authorization.slice(7).trim();
      }

      const device = token
        ? db.prepare('SELECT * FROM devices WHERE device_token = ?').get(token)
        : null;

      if (!device) {
        ws.close(4001, 'Invalid device token');
        return;
      }

      addSocket(deviceSockets, device.id, ws);
      touchDevice(device.id);
      broadcastToUi(device.user_id, { type: 'DEVICE_STATUS', device_id: device.id, is_online: true });

      sendJson(ws, {
        type: 'CONNECTED',
        mode: 'device',
        device_id: device.id,
        role: device.role,
        name: device.name
      });

      // If slave connects, immediately flush any pending signals queued while offline
      if (device.role === 'slave' && device.is_active) {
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
        `).all(device.id);

        for (const item of pending) {
          const adjustedOrderType = device.reverse_copy ? flipOrderType(item.order_type) : item.order_type;
          sendJson(ws, {
            type: 'TRADE_SIGNAL',
            delivery_id: item.delivery_id,
            signal_id: item.signal_id,
            host_device_id: item.host_device_id,
            host_name: item.host_name,
            action: item.action,
            ticket: item.ticket,
            symbol: item.adjusted_symbol,
            order_type: adjustedOrderType,
            volume: item.adjusted_volume,
            price: item.price,
            sl: item.sl,
            tp: item.tp,
            comment: item.comment,
            created_at: item.created_at
          });
          db.prepare("UPDATE signal_deliveries SET status = 'delivered', updated_at = datetime('now') WHERE id = ?").run(item.delivery_id);
        }
      }

      ws.on('message', (raw) => {
        let msg;
        try {
          msg = JSON.parse(String(raw));
        } catch {
          sendJson(ws, { type: 'ERROR', error: 'Invalid JSON' });
          return;
        }

        const freshDevice = db.prepare('SELECT * FROM devices WHERE id = ?').get(device.id);
        if (!freshDevice) {
          ws.close(4004, 'Device deleted');
          return;
        }

        touchDevice(freshDevice.id);

        if (msg.type === 'PING' || msg.type === 'HEARTBEAT') {
          sendJson(ws, { type: 'PONG', server_time: new Date().toISOString() });
          return;
        }

        if (msg.type === 'TRADE_SIGNAL') {
          if (freshDevice.role !== 'host') {
            sendJson(ws, { type: 'ERROR', error: 'Only host devices can send trade signals' });
            return;
          }
          if (!freshDevice.is_active) {
            sendJson(ws, { type: 'ERROR', error: 'Host device is paused' });
            return;
          }
          try {
            const res = relayTradeSignal(freshDevice, msg);
            sendJson(ws, { type: 'SIGNAL_ACCEPTED', signal_id: res.signal.id, deliveries_count: res.deliveries.length });
          } catch (err) {
            sendJson(ws, { type: 'ERROR', error: err.message });
          }
          return;
        }

        if (msg.type === 'ACK') {
          if (freshDevice.role !== 'slave') {
            sendJson(ws, { type: 'ERROR', error: 'Only slave devices can ACK deliveries' });
            return;
          }
          const updated = acknowledgeDelivery(freshDevice, msg);
          sendJson(ws, { type: 'ACK_RECORDED', ok: Boolean(updated), delivery_id: msg.delivery_id });
        }
      });

      ws.on('close', () => {
        removeSocket(deviceSockets, device.id, ws);
        if (!isDeviceWsOnline(device.id)) {
          broadcastToUi(device.user_id, { type: 'DEVICE_STATUS', device_id: device.id, is_online: false });
        }
      });
    });

    return wss;
  }

  return {
    relayTradeSignal,
    acknowledgeDelivery,
    isDeviceWsOnline,
    touchDevice,
    flipOrderType,
    attachWebSocketServer
  };
}

module.exports = { createCopyRelay };

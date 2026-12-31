'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { DatabaseSync } = require('node:sqlite');

/**
 * Initialize SQLite database and ensure schema exists.
 * @param {string} [dbPath] Optional path to database file (or ':memory:').
 * @returns {DatabaseSync}
 */
function initDb(dbPath) {
  const resolvedPath = dbPath || process.env.DB_PATH || path.join(__dirname, '..', 'data', 'mt5copy.db');
  if (resolvedPath !== ':memory:') {
    fs.mkdirSync(path.dirname(resolvedPath), { recursive: true });
  }

  const db = new DatabaseSync(resolvedPath);
  db.exec('PRAGMA foreign_keys = ON;');
  if (resolvedPath !== ':memory:') {
    db.exec('PRAGMA journal_mode = WAL;');
  }

  db.exec(`
    CREATE TABLE IF NOT EXISTS users (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      name TEXT NOT NULL,
      email TEXT NOT NULL UNIQUE,
      password_hash TEXT NOT NULL,
      created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );

    CREATE TABLE IF NOT EXISTS sessions (
      id TEXT PRIMARY KEY,
      user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      expires_at TEXT NOT NULL,
      created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );

    CREATE TABLE IF NOT EXISTS devices (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      name TEXT NOT NULL,
      role TEXT NOT NULL CHECK(role IN ('host', 'slave')),
      device_token TEXT NOT NULL UNIQUE,
      account_number TEXT NOT NULL DEFAULT '',
      broker TEXT NOT NULL DEFAULT '',
      host_device_id INTEGER REFERENCES devices(id) ON DELETE SET NULL,
      lot_multiplier REAL NOT NULL DEFAULT 1.0,
      max_lot REAL NOT NULL DEFAULT 100.0,
      reverse_copy INTEGER NOT NULL DEFAULT 0,
      symbol_prefix TEXT NOT NULL DEFAULT '',
      symbol_suffix TEXT NOT NULL DEFAULT '',
      is_active INTEGER NOT NULL DEFAULT 1,
      last_seen_at TEXT,
      created_at TEXT NOT NULL DEFAULT (datetime('now')),
      updated_at TEXT NOT NULL DEFAULT (datetime('now'))
    );

    CREATE TABLE IF NOT EXISTS trade_signals (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      host_device_id INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
      action TEXT NOT NULL CHECK(action IN ('OPEN', 'MODIFY', 'CLOSE', 'PARTIAL_CLOSE')),
      ticket TEXT NOT NULL,
      symbol TEXT NOT NULL,
      order_type TEXT NOT NULL,
      volume REAL NOT NULL,
      price REAL NOT NULL DEFAULT 0,
      sl REAL NOT NULL DEFAULT 0,
      tp REAL NOT NULL DEFAULT 0,
      comment TEXT NOT NULL DEFAULT '',
      created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );

    CREATE TABLE IF NOT EXISTS signal_deliveries (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      signal_id INTEGER NOT NULL REFERENCES trade_signals(id) ON DELETE CASCADE,
      slave_device_id INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
      status TEXT NOT NULL CHECK(status IN ('pending', 'delivered', 'executed', 'failed')) DEFAULT 'pending',
      adjusted_volume REAL NOT NULL,
      adjusted_symbol TEXT NOT NULL,
      slave_ticket TEXT NOT NULL DEFAULT '',
      error_message TEXT NOT NULL DEFAULT '',
      updated_at TEXT NOT NULL DEFAULT (datetime('now'))
    );

    CREATE INDEX IF NOT EXISTS idx_devices_user ON devices(user_id);
    CREATE INDEX IF NOT EXISTS idx_devices_host ON devices(host_device_id);
    CREATE INDEX IF NOT EXISTS idx_signals_user ON trade_signals(user_id, created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_deliveries_slave ON signal_deliveries(slave_device_id, status);
  `);

  return db;
}

module.exports = { initDb };

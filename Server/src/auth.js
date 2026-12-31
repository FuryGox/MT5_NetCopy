'use strict';

const crypto = require('node:crypto');

const SESSION_COOKIE = 'mt5copy_session';
const SESSION_TTL_MS = 7 * 24 * 60 * 60 * 1000;

/**
 * Hash a plaintext password using scrypt with a random 16-byte salt.
 * @param {string} password
 * @returns {string}
 */
function hashPassword(password) {
  const salt = crypto.randomBytes(16).toString('hex');
  const derived = crypto.scryptSync(password, salt, 64).toString('hex');
  return `${salt}:${derived}`;
}

/**
 * Verify a plaintext password against a stored scrypt hash.
 * @param {string} password
 * @param {string} stored
 * @returns {boolean}
 */
function verifyPassword(password, stored) {
  const parts = String(stored || '').split(':');
  if (parts.length !== 2) return false;
  const [salt, expectedHex] = parts;
  const actualBuf = crypto.scryptSync(password, salt, 64);
  const expectedBuf = Buffer.from(expectedHex, 'hex');
  if (actualBuf.length !== expectedBuf.length) return false;
  return crypto.timingSafeEqual(actualBuf, expectedBuf);
}

/**
 * Generate a cryptographically random token.
 * @param {string} [prefix]
 * @param {number} [bytes]
 * @returns {string}
 */
function generateToken(prefix = '', bytes = 24) {
  return prefix + crypto.randomBytes(bytes).toString('hex');
}

/**
 * Parse Cookie header into key-value map.
 * @param {string|undefined} cookieHeader
 * @returns {Record<string, string>}
 */
function parseCookies(cookieHeader) {
  const cookies = {};
  if (!cookieHeader) return cookies;
  for (const part of cookieHeader.split(';')) {
    const idx = part.indexOf('=');
    if (idx === -1) continue;
    const key = part.slice(0, idx).trim();
    const val = part.slice(idx + 1).trim();
    try {
      cookies[key] = decodeURIComponent(val);
    } catch {
      cookies[key] = val;
    }
  }
  return cookies;
}

/**
 * Create a new session in SQLite and return its ID and expiry ISO string.
 * @param {import('node:sqlite').DatabaseSync} db
 * @param {number} userId
 */
function createSession(db, userId) {
  const id = generateToken('', 32);
  const expiresAt = new Date(Date.now() + SESSION_TTL_MS).toISOString();
  db.prepare('INSERT INTO sessions (id, user_id, expires_at) VALUES (?, ?, ?)').run(id, userId, expiresAt);
  return { id, expiresAt };
}

/**
 * Look up an active user from request cookie or Bearer token.
 * @param {import('node:sqlite').DatabaseSync} db
 * @param {import('express').Request} req
 */
function getAuthenticatedUser(db, req) {
  const cookies = parseCookies(req.headers.cookie);
  let sessionId = cookies[SESSION_COOKIE];

  if (!sessionId && req.headers.authorization?.startsWith('Bearer ')) {
    sessionId = req.headers.authorization.slice(7).trim();
  }

  if (!sessionId) return null;

  const row = db.prepare(`
    SELECT u.id, u.name, u.email, u.created_at, s.expires_at
    FROM sessions s
    JOIN users u ON u.id = s.user_id
    WHERE s.id = ?
  `).get(sessionId);

  if (!row) return null;
  if (new Date(row.expires_at).getTime() <= Date.now()) {
    db.prepare('DELETE FROM sessions WHERE id = ?').run(sessionId);
    return null;
  }

  return {
    id: row.id,
    name: row.name,
    email: row.email,
    created_at: row.created_at,
    sessionId
  };
}

/**
 * Express middleware requiring an authenticated user.
 * @param {import('node:sqlite').DatabaseSync} db
 */
function requireAuth(db) {
  return (req, res, next) => {
    const user = getAuthenticatedUser(db, req);
    if (!user) {
      return res.status(401).json({ error: 'Authentication required' });
    }
    req.user = user;
    next();
  };
}

module.exports = {
  SESSION_COOKIE,
  SESSION_TTL_MS,
  hashPassword,
  verifyPassword,
  generateToken,
  parseCookies,
  createSession,
  getAuthenticatedUser,
  requireAuth
};

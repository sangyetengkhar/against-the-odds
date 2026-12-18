// GET /api/health — used by Render's health check and handy during the demo.
import { query } from '../config/db.js';
import { getProviderInfo, getProviderStatus } from '../services/footballService.js';

export async function getHealth(_req, res) {
  let database = 'ok';
  try {
    await query('SELECT 1');
  } catch {
    database = 'unavailable';
  }

  const healthy = database === 'ok';
  res.status(healthy ? 200 : 503).json({
    data: {
      status: healthy ? 'ok' : 'degraded',
      database,
      football: getProviderStatus(),
      uptimeSeconds: Math.round(process.uptime()),
      timestamp: new Date().toISOString(),
    },
  });
}

// GET /api/provider — which football data provider is active, for attribution in the UI.
export function getProvider(_req, res) {
  res.status(200).json({ data: getProviderInfo() });
}

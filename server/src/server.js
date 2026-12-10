// Entry point: starts the HTTP server.
import { createApp } from './app.js';
import { config } from './config/env.js';
import { pool } from './config/db.js';

const app = createApp();

const server = app.listen(config.port, () => {
  console.log(`Against the Odds API listening on port ${config.port} (football data: ${config.football.provider}, season ${config.football.season})`);
});

// Close connections cleanly when Render (or Ctrl+C) stops the process.
function shutdown(signal) {
  console.log(`${signal} received, shutting down`);
  server.close(() => pool.end().then(() => process.exit(0)));
}
process.on('SIGTERM', () => shutdown('SIGTERM'));
process.on('SIGINT', () => shutdown('SIGINT'));

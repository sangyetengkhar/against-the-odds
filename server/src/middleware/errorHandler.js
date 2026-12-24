// Centralised error handling. Every error in the app ends up here and is
// converted to the same JSON shape: { error: { message, details? } }.
import { config } from '../config/env.js';

export function notFoundHandler(req, res) {
  res.status(404).json({ error: { message: `Route not found: ${req.method} ${req.originalUrl}` } });
}

// eslint-disable-next-line no-unused-vars -- Express needs all four arguments to treat this as an error handler.
export function errorHandler(error, req, res, next) {
  // Malformed JSON body sent by the client.
  if (error.type === 'entity.parse.failed') {
    return res.status(400).json({ error: { message: 'Request body must be valid JSON' } });
  }

  // Postgres constraint violations that slipped past validation.
  if (error.code === '23505') {
    return res.status(409).json({ error: { message: 'That record already exists' } });
  }
  if (error.code === '23503' || error.code === '23514') {
    return res.status(400).json({ error: { message: 'The request breaks a data rule' } });
  }

  const statusCode = error.statusCode || 500;

  if (statusCode >= 500) {
    // Log the full error on the server only. Never log request bodies (they may contain passwords).
    console.error(`[error] ${req.method} ${req.originalUrl}:`, error);
  }

  const body = {
    error: {
      message: statusCode >= 500 && !error.statusCode ? 'Something went wrong on our side' : error.message,
    },
  };
  if (error.details) body.error.details = error.details;
  // Stack traces are only included during local development.
  if (!config.isProduction && !config.isTest && statusCode >= 500) body.error.stack = error.stack;

  return res.status(statusCode).json(body);
}

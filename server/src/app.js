// Builds the Express application (without starting it, so tests can import it).
import express from 'express';
import cors from 'cors';
import helmet from 'helmet';
import { config } from './config/env.js';
import apiRoutes from './routes/index.js';
import { errorHandler, notFoundHandler } from './middleware/errorHandler.js';

export function createApp() {
  const app = express();

  // Render sits behind a proxy; trust it so rate limiting sees the real client IP.
  app.set('trust proxy', 1);

  app.use(helmet()); // sensible security headers
  app.use(
    cors({
      origin(origin, callback) {
        // Allow non-browser tools (curl, health checks) and the configured frontend origins.
        if (!origin || config.clientOrigins.includes(origin)) return callback(null, true);
        return callback(null, false);
      },
      methods: ['GET', 'POST', 'PUT', 'DELETE'],
      allowedHeaders: ['Content-Type', 'Authorization'],
    }),
  );
  app.use(express.json({ limit: '20kb' }));

  app.get('/', (_req, res) => res.json({ data: { name: 'Against the Odds API', docs: '/api/health' } }));
  app.use('/api', apiRoutes);

  app.use(notFoundHandler);
  app.use(errorHandler);

  return app;
}

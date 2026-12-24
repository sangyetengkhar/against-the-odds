// Mounts every feature router under /api.
import { Router } from 'express';
import authRoutes from './authRoutes.js';
import matchRoutes from './matchRoutes.js';
import predictionRoutes from './predictionRoutes.js';
import { getHealth, getProvider } from '../controllers/healthController.js';

const router = Router();

router.get('/health', getHealth);
router.get('/provider', getProvider);
router.use('/auth', authRoutes);
router.use('/matches', matchRoutes);
router.use('/predictions', predictionRoutes);

export default router;

// /api/matches — public football data and statistical analysis.
import { Router } from 'express';
import * as matchController from '../controllers/matchController.js';
import { validateIdParam } from '../middleware/validate.js';

const router = Router();

router.get('/', matchController.listMatches);
router.get('/:id', validateIdParam, matchController.getMatch);
router.get('/:id/analysis', validateIdParam, matchController.getMatchAnalysis);

export default router;

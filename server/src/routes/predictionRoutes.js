// /api/predictions — the logged-in user's predictions (full CRUD).
import { Router } from 'express';
import * as predictionController from '../controllers/predictionController.js';
import { requireAuth } from '../middleware/auth.js';
import { validateCreatePrediction, validateIdParam, validateUpdatePrediction } from '../middleware/validate.js';

const router = Router();

router.use(requireAuth); // every prediction route needs a logged-in user

router.get('/', predictionController.listPredictions);
router.post('/', validateCreatePrediction, predictionController.createPrediction);
router.put('/:id', validateIdParam, validateUpdatePrediction, predictionController.updatePrediction);
router.delete('/:id', validateIdParam, predictionController.deletePrediction);

export default router;

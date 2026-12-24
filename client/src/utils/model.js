// Model weights shown in the UI — mirrors WEIGHTS in backend/app/prediction/engine.py (do not change one without the other).
export const MODEL_WEIGHTS = [
  { label: 'Recent form', value: 35, detail: 'points per game over the last five matches' },
  { label: 'Attack', value: 25, detail: 'goals scored per game' },
  { label: 'Defence', value: 20, detail: 'goals conceded per game' },
  { label: 'Home advantage', value: 10, detail: 'a fixed edge for the home side' },
  { label: 'Head-to-head', value: 10, detail: 'results of recent meetings' },
];

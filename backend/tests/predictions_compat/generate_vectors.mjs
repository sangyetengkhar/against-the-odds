// Exports what Express's prediction validators (server/src/middleware/validate.js, unchanged)
// make of synthetic request bodies, and what JavaScript's Number() makes of JSON values, for
// the Python compatibility tests.
//
//   node backend/tests/predictions_compat/generate_vectors.mjs           writes vectors.json next to this script
//   node backend/tests/predictions_compat/generate_vectors.mjs --check   fails if it differs from a fresh export
//
// Bodies are JSON texts, parsed by JSON.parse here and by Python's json module in the tests, so
// both sides start from the same text (a missing body is null: Express leaves req.body
// undefined). The file stays valid after Express is retired; to regenerate it then, check out
// v1.0.0's server/ first.
import { readFile, writeFile } from 'node:fs/promises';
import { validateCreatePrediction, validateUpdatePrediction } from '../../../server/src/middleware/validate.js';

const OUT = new URL('./vectors.json', import.meta.url);

const VALUES = [
  'null', 'true', 'false', '0', '-0', '7', '1.5', '1e3', '1e400', '-1e400', '123456789012345678901234567890',
  '""', '" "', '"7"', '" 7 "', '"\\u00a07\\u00a0"', '"\\ufeff7"', '"\\u20287"', '"7\\n"', '"1e3"', '"1E3"',
  '".5"', '"5."', '"+5"', '"-5"', '"0x1f"', '"0X1F"', '"0b11"', '"0o17"', '"-0x1f"', '"0x"', '"1_000"',
  '"Infinity"', '"-Infinity"', '"infinity"', '"NaN"', '"\\u0661"', '"\\uff17"', '"12px"', '"1,2"',
  '[]', '[7]', '["7"]', '[" 7 "]', '[[7]]', '[[]]', '[null]', '[true]', '[false]', '[{}]', '[7, 8]', '[-0]',
  '[1e21]', '{}', '{"valueOf": 7}',
];

const CREATE = [
  null, '{}', '[]', '[1, 2]',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": 2, "predictedAwayScore": 1}',
  '{"matchId": 10, "predictedOutcome": "home"}',
  '{"matchId": 10, "predictedOutcome": " HOME"}',
  '{"matchId": 10, "predictedOutcome": "Draw"}',
  '{"matchId": 10, "predictedOutcome": "aWaY"}',
  '{"matchId": 10, "predictedOutcome": "WIN"}',
  '{"matchId": 10, "predictedOutcome": 1}',
  '{"matchId": 10, "predictedOutcome": ["HOME"]}',
  '{"matchId": 10, "predictedOutcome": null}',
  '{"matchId": 10, "predictedOutcome": "dr\\u0061w"}',
  '{"matchId": 10, "predictedOutcome": "DRAW\\u0000"}',
  '{"matchId": 1, "predictedOutcome": "DRAW"}',
  '{"matchId": 2147483647, "predictedOutcome": "DRAW"}',
  '{"matchId": 2147483648, "predictedOutcome": "DRAW"}',
  '{"matchId": 0, "predictedOutcome": "DRAW"}',
  '{"matchId": -1, "predictedOutcome": "DRAW"}',
  '{"matchId": 1.5, "predictedOutcome": "DRAW"}',
  '{"matchId": 10.0, "predictedOutcome": "DRAW"}',
  '{"matchId": 1e1, "predictedOutcome": "DRAW"}',
  '{"matchId": 1e400, "predictedOutcome": "DRAW"}',
  '{"matchId": "10", "predictedOutcome": "DRAW"}',
  '{"matchId": " 10 ", "predictedOutcome": "DRAW"}',
  '{"matchId": "1.1e1", "predictedOutcome": "DRAW"}',
  '{"matchId": "0xA", "predictedOutcome": "DRAW"}',
  '{"matchId": "", "predictedOutcome": "DRAW"}',
  '{"matchId": "abc", "predictedOutcome": "DRAW"}',
  '{"matchId": null, "predictedOutcome": "DRAW"}',
  '{"matchId": true, "predictedOutcome": "DRAW"}',
  '{"matchId": false, "predictedOutcome": "DRAW"}',
  '{"matchId": [10], "predictedOutcome": "DRAW"}',
  '{"matchId": ["10"], "predictedOutcome": "DRAW"}',
  '{"matchId": [10, 11], "predictedOutcome": "DRAW"}',
  '{"matchId": {}, "predictedOutcome": "DRAW"}',
  '{"predictedOutcome": "DRAW"}',
  '{"matchId": 0, "predictedOutcome": "X", "predictedHomeScore": 1}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": 0, "predictedAwayScore": 2}',
  '{"matchId": 10, "predictedOutcome": "AWAY", "predictedHomeScore": 2, "predictedAwayScore": 0}',
  '{"matchId": 10, "predictedOutcome": "DRAW", "predictedHomeScore": 1, "predictedAwayScore": 2}',
  '{"matchId": 10, "predictedOutcome": "DRAW", "predictedHomeScore": 3, "predictedAwayScore": 3}',
  '{"matchId": 10, "predictedOutcome": "WIN", "predictedHomeScore": 3, "predictedAwayScore": 1}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": 2}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedAwayScore": 2}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": 2, "predictedAwayScore": null}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": 2, "predictedAwayScore": ""}',
  '{"matchId": 10, "predictedOutcome": "DRAW", "predictedHomeScore": null, "predictedAwayScore": ""}',
  '{"matchId": 10, "predictedOutcome": "DRAW", "predictedHomeScore": "", "predictedAwayScore": ""}',
  '{"matchId": 10, "predictedOutcome": "DRAW", "predictedHomeScore": false, "predictedAwayScore": 0}',
  '{"matchId": 10, "predictedOutcome": "DRAW", "predictedHomeScore": false, "predictedAwayScore": null}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": true, "predictedAwayScore": false}',
  '{"matchId": 10, "predictedOutcome": "DRAW", "predictedHomeScore": [], "predictedAwayScore": 0}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": [2], "predictedAwayScore": ["1"]}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": " 2 ", "predictedAwayScore": "1"}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": "0x2", "predictedAwayScore": "0b1"}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": "2.0", "predictedAwayScore": "1."}',
  '{"matchId": 10, "predictedOutcome": "DRAW", "predictedHomeScore": -0, "predictedAwayScore": 0}',
  '{"matchId": 10, "predictedOutcome": "DRAW", "predictedHomeScore": "-0", "predictedAwayScore": "0"}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": 20, "predictedAwayScore": 19}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": 21, "predictedAwayScore": 0}',
  '{"matchId": 10, "predictedOutcome": "AWAY", "predictedHomeScore": -1, "predictedAwayScore": 0}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": 1.5, "predictedAwayScore": 0}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": 2.0, "predictedAwayScore": 1e0}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": "abc", "predictedAwayScore": 0}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": {}, "predictedAwayScore": 0}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": 1e400, "predictedAwayScore": 0}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": " ", "predictedAwayScore": 0}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": "\\u00a01", "predictedAwayScore": "\\t0\\n"}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": "\\u0661", "predictedAwayScore": 0}',
  '{"matchId": 10, "predictedOutcome": "HOME", "predictedHomeScore": 2, "predictedAwayScore": 1, "userId": 99, "id": 5}',
];

// Updates take no matchId (a given one is ignored and dropped).
const UPDATE = [
  null, '{}', '[]',
  '{"predictedOutcome": "DRAW"}',
  '{"predictedOutcome": "away", "predictedHomeScore": 0, "predictedAwayScore": 1}',
  '{"predictedOutcome": "HOME", "predictedHomeScore": 1, "predictedAwayScore": 1}',
  '{"predictedOutcome": "HOME", "predictedHomeScore": 1}',
  '{"matchId": "abc", "predictedOutcome": "DRAW"}',
  '{"matchId": 11, "predictedOutcome": "HOME", "predictedHomeScore": 3, "predictedAwayScore": 0}',
  '{"predictedOutcome": "WIN", "predictedHomeScore": 30, "predictedAwayScore": 0}',
];

function numberOf(value) {
  const number = Number(value);
  if (Number.isNaN(number)) return 'NaN';
  if (!Number.isFinite(number)) return number > 0 ? 'Infinity' : '-Infinity';
  return Object.is(number, -0) ? '-0' : number;
}

function validate(validator, text) {
  const req = { body: text === null ? undefined : JSON.parse(text) };
  let outcome;
  validator(req, {}, (error) => {
    outcome = error
      ? { status: error.statusCode, message: error.message, details: error.details }
      : { result: req.body };
  });
  return { input: text, ...outcome };
}

function build() {
  return {
    description: 'Generated by generate_vectors.mjs from the unchanged Express validators. Never edit by hand.',
    numbers: VALUES.map((text) => ({ value: text, number: numberOf(JSON.parse(text)) })),
    create: CREATE.map((text) => validate(validateCreatePrediction, text)),
    update: UPDATE.map((text) => validate(validateUpdatePrediction, text)),
  };
}

// Non-ASCII characters are written as \u escapes, so invisible ones (a no-break space) show in diffs.
const json = JSON.stringify(build(), null, 2).replace(
  /[\u007f-\uffff]/g,
  (character) => `\\u${character.charCodeAt(0).toString(16).padStart(4, '0')}`,
);
const text = `${json}\n`;
if (process.argv.includes('--check')) {
  const current = await readFile(OUT, 'utf8');
  if (current !== text) {
    console.error('vectors.json differs from a fresh export: regenerate it and review the change');
    process.exit(1);
  }
  console.log('vectors.json is current');
} else {
  await writeFile(OUT, text);
  console.log('wrote vectors.json');
}

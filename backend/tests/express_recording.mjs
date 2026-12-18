// Shared by the scripts that record Express's results for the Python comparisons
// (repository_parity/ and football_parity/): masks the times that differ between runs and
// writes the recording, or with --check fails if the committed recording differs.
import { readFile, writeFile } from 'node:fs/promises';

const ISO_DATE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/;

// Replaces an ISO timestamp, after checking that it is one, so a mask never hides a value of
// the wrong kind.
export function maskTime(value, label, placeholder) {
  if (typeof value !== 'string' || !ISO_DATE.test(value)) throw new Error(`${label} is not an ISO timestamp`);
  return placeholder;
}

// Replaces the values of the named keys (at any depth, also inside lists) after checking that
// each is an ISO timestamp (null values are kept).
export function maskTimes(value, keys, placeholder, key = null) {
  if (Array.isArray(value)) return value.map((item) => maskTimes(item, keys, placeholder, key));
  if (value !== null && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value).map(([name, item]) => [name, maskTimes(item, keys, placeholder, name)]));
  }
  if (keys.has(key) && value !== null) return maskTime(value, key, placeholder);
  return value;
}

// Non-ASCII characters are written as \u escapes, so invisible ones show in diffs.
export async function writeOrCheck(url, recording) {
  const json = JSON.stringify(recording, null, 2).replace(
    /[\u007f-\uffff]/g,
    (character) => `\\u${character.charCodeAt(0).toString(16).padStart(4, '0')}`,
  );
  const text = `${json}\n`;
  const name = url.pathname.split('/').at(-1);
  if (process.argv.includes('--check')) {
    const current = await readFile(url, 'utf8');
    if (current !== text) {
      console.error(`${name} differs from a fresh recording: record it again and review the change`);
      process.exit(1);
    }
    console.log(`${name} is current`);
  } else {
    await writeFile(url, text);
    console.log(`wrote ${name}`);
  }
}

// Safety checks for the database used by the automated tests.
// The integration tests drop and recreate every table, so they must only ever run against
// a dedicated local test database. env.js runs these checks while the configuration loads,
// before db.js opens a connection, so an unsafe setup fails before any query is sent.

const LOCAL_HOSTS = new Set(['localhost', '127.0.0.1', '::1']);
const DEFAULT_PORT = '5432';

/**
 * Reads the parts of a PostgreSQL connection string that identify a database.
 * `pg` lets ?host= and ?port= in the query string override the values before them,
 * so those overrides are what count.
 */
export function describeDatabaseUrl(connectionString) {
  let url;
  try {
    url = new URL(connectionString);
  } catch {
    throw new Error('is not a valid PostgreSQL connection string');
  }
  if (url.protocol !== 'postgres:' && url.protocol !== 'postgresql:') {
    throw new Error('must start with postgres:// or postgresql://');
  }

  const host = (url.searchParams.get('host') ?? url.hostname).replace(/^\[|\]$/g, '').toLowerCase();
  const port = url.searchParams.get('port') || url.port || DEFAULT_PORT;
  const database = decodeURIComponent(url.pathname.slice(1));
  const isSocket = host.startsWith('/'); // a Unix socket directory on this machine

  return { host, port, database, isLocal: isSocket || LOCAL_HOSTS.has(host) };
}

/**
 * Throws unless TEST_DATABASE_URL names a local database whose name ends in "_test"
 * and which is not the development database (DATABASE_URL).
 */
export function assertSafeTestDatabase({ testUrl, developmentUrl }) {
  if (!testUrl) {
    throw new Error(
      'TEST_DATABASE_URL is required when NODE_ENV=test. The tests drop and recreate tables, ' +
        'so they never fall back to DATABASE_URL.',
    );
  }

  let test;
  try {
    test = describeDatabaseUrl(testUrl);
  } catch (error) {
    throw new Error(`TEST_DATABASE_URL ${error.message}`, { cause: error });
  }
  if (!test.host) {
    throw new Error('TEST_DATABASE_URL must name its host (for example localhost).');
  }
  if (!test.isLocal) {
    throw new Error(`TEST_DATABASE_URL must point to a database on this machine, not "${test.host}".`);
  }
  if (!test.database.endsWith('_test')) {
    throw new Error(`TEST_DATABASE_URL must name a database ending in "_test" (got "${test.database || '(none)'}").`);
  }

  if (developmentUrl) {
    let development = null;
    try {
      development = describeDatabaseUrl(developmentUrl);
    } catch {
      // An unreadable DATABASE_URL cannot be compared; the checks above still hold.
    }
    // Every local host name and socket reaches the same server, so only port and name tell them apart.
    const sameServer =
      development &&
      development.port === test.port &&
      (development.host === test.host || (development.isLocal && test.isLocal));
    if (sameServer && development.database === test.database) {
      throw new Error('TEST_DATABASE_URL and DATABASE_URL point to the same database. Use a separate test database.');
    }
  }

  return test;
}

/**
 * Confirms, over the live connection, that the connected database is a test database.
 * Tests call this before dropping tables, as a second check after the one in env.js.
 */
export async function assertConnectedToTestDatabase(pool) {
  const { rows } = await pool.query('SELECT current_database() AS name');
  const name = rows[0]?.name ?? '';
  if (!name.endsWith('_test')) {
    throw new Error(`Refusing to reset tables: connected to "${name}", which is not a test database.`);
  }
  return name;
}

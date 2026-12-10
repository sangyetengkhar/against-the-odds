// Runs an API call when the component mounts (or deps change) and tracks
// loading / error / data. Cancels the request if the component unmounts.
import { useCallback, useEffect, useState } from 'react';

export function useApi(fetcher, deps = []) {
  const [reloadCount, setReloadCount] = useState(0);
  // Each request is identified by its dependencies; a result only counts if it matches the current key.
  const requestKey = JSON.stringify([...deps, reloadCount]);
  const [result, setResult] = useState({ key: null, data: null, meta: null, error: null });

  useEffect(() => {
    const controller = new AbortController();
    fetcher(controller.signal)
      .then((response) => setResult({ key: requestKey, data: response?.data ?? null, meta: response?.meta ?? null, error: null }))
      .catch((error) => {
        if (error.name !== 'AbortError') setResult({ key: requestKey, data: null, meta: null, error });
      });
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the request key captures the caller's dependencies
  }, [requestKey]);

  const loading = result.key !== requestKey;
  const reload = useCallback(() => setReloadCount((count) => count + 1), []);
  // Lets a page update its data locally after a successful create/update/delete.
  const setData = useCallback((updater) => {
    setResult((previous) => ({ ...previous, data: typeof updater === 'function' ? updater(previous.data) : updater }));
  }, []);

  return {
    data: loading ? null : result.data,
    meta: loading ? null : result.meta,
    error: loading ? null : result.error,
    loading,
    reload,
    setData,
  };
}

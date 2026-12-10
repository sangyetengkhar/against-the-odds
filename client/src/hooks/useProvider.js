// Which football data provider the server is using (for attribution and labels).
// Fetched once per page load and shared by every component that asks.
import { useEffect, useState } from 'react';
import { api } from '../services/api.js';

let providerPromise = null;

function loadProvider() {
  if (!providerPromise) {
    providerPromise = api
      .getProvider()
      .then((response) => response.data)
      .catch(() => {
        providerPromise = null; // try again next time a component mounts
        return null;
      });
  }
  return providerPromise;
}

export function useProvider() {
  const [provider, setProvider] = useState(null);
  useEffect(() => {
    let active = true;
    loadProvider().then((data) => {
      if (active) setProvider(data);
    });
    return () => {
      active = false;
    };
  }, []);
  return provider; // null while loading or if the request failed
}

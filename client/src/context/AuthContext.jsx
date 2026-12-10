// Global authentication state: who is logged in, plus login/register/logout actions.
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { api, setUnauthorizedHandler, tokenStore } from '../services/api.js';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  // True until we've checked whether a saved token is still valid.
  const [initializing, setInitializing] = useState(() => Boolean(tokenStore.get()));

  const clearSession = useCallback(() => {
    tokenStore.clear();
    setUser(null);
  }, []);

  // On first load, restore the session from a saved token (survives page refresh).
  useEffect(() => {
    setUnauthorizedHandler(clearSession);
    if (!tokenStore.get()) return;
    api
      .me()
      .then(({ data }) => setUser(data.user))
      .catch(() => clearSession())
      .finally(() => setInitializing(false));
  }, [clearSession]);

  const startSession = useCallback(({ data }) => {
    tokenStore.set(data.token);
    setUser(data.user);
    return data.user;
  }, []);

  const login = useCallback(async (credentials) => startSession(await api.login(credentials)), [startSession]);
  const register = useCallback(async (details) => startSession(await api.register(details)), [startSession]);

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } catch {
      /* the token is discarded locally either way */
    }
    clearSession();
  }, [clearSession]);

  const value = useMemo(
    () => ({ user, isAuthenticated: Boolean(user), initializing, login, register, logout }),
    [user, initializing, login, register, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) throw new Error('useAuth must be used inside <AuthProvider>');
  return context;
}

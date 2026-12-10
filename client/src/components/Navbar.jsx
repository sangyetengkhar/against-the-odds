import { useState } from 'react';
import { NavLink, useLocation, useNavigate } from 'react-router-dom';
import { LogOut, Menu, X } from 'lucide-react';
import Logo from './Logo.jsx';
import { useAuth } from '../context/AuthContext.jsx';

const linkClass = ({ isActive }) =>
  `relative rounded-md px-3 py-2 text-sm font-medium transition-colors ${
    isActive ? 'text-ink' : 'text-muted hover:text-ink'
  }`;

function NavItems({ onNavigate }) {
  return (
    <>
      <NavLink to="/dashboard" className={linkClass} onClick={onNavigate}>
        {({ isActive }) => (
          <>
            Fixtures
            {isActive && <span className="absolute inset-x-3 -bottom-[13px] hidden h-0.5 bg-lime md:block" />}
          </>
        )}
      </NavLink>
      <NavLink to="/predictions" className={linkClass} onClick={onNavigate}>
        {({ isActive }) => (
          <>
            My Predictions
            {isActive && <span className="absolute inset-x-3 -bottom-[13px] hidden h-0.5 bg-lime md:block" />}
          </>
        )}
      </NavLink>
    </>
  );
}

export default function Navbar() {
  const { user, isAuthenticated, logout } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  // The mobile menu remembers which page it was opened on, so it closes itself on navigation.
  const [openOnPath, setOpenOnPath] = useState(null);
  const open = openOnPath === location.pathname;
  const setOpen = (value) => setOpenOnPath(value ? location.pathname : null);

  async function handleLogout() {
    await logout();
    navigate('/');
  }

  return (
    <header className="sticky top-0 z-40 border-b border-pitch-700 bg-pitch-900/90 backdrop-blur">
      <nav className="container-page flex h-16 items-center justify-between gap-4" aria-label="Main">
        <Logo />

        <div className="hidden items-center gap-1 md:flex">
          <NavItems />
        </div>

        <div className="hidden items-center gap-2 md:flex">
          {isAuthenticated ? (
            <>
              <span className="mr-1 flex items-center gap-2 text-sm text-muted">
                <span className="grid h-8 w-8 place-items-center rounded-full bg-pitch-700 font-display text-sm font-bold text-lime uppercase">
                  {user.name[0]}
                </span>
                <span className="max-w-32 truncate">{user.name}</span>
              </span>
              <button type="button" onClick={handleLogout} className="btn-ghost">
                <LogOut size={16} aria-hidden="true" /> Log out
              </button>
            </>
          ) : (
            <>
              <NavLink to="/login" className="btn-ghost">
                Log in
              </NavLink>
              <NavLink to="/register" className="btn-primary">
                Create account
              </NavLink>
            </>
          )}
        </div>

        <button
          type="button"
          className="btn-ghost -mr-2 px-2 md:hidden"
          aria-expanded={open}
          aria-controls="mobile-menu"
          aria-label={open ? 'Close menu' : 'Open menu'}
          onClick={() => setOpen(!open)}
        >
          {open ? <X size={22} /> : <Menu size={22} />}
        </button>
      </nav>

      {open && (
        <div id="mobile-menu" className="border-t border-pitch-700 bg-pitch-900 md:hidden">
          <div className="container-page flex flex-col gap-1 py-3">
            <NavItems onNavigate={() => setOpen(false)} />
            <div className="mt-2 flex flex-col gap-2 border-t border-pitch-700 pt-3">
              {isAuthenticated ? (
                <>
                  <p className="px-3 text-sm text-muted">Signed in as {user.name}</p>
                  <button type="button" onClick={handleLogout} className="btn-secondary">
                    <LogOut size={16} aria-hidden="true" /> Log out
                  </button>
                </>
              ) : (
                <>
                  <NavLink to="/login" className="btn-secondary">
                    Log in
                  </NavLink>
                  <NavLink to="/register" className="btn-primary">
                    Create account
                  </NavLink>
                </>
              )}
            </div>
          </div>
        </div>
      )}
    </header>
  );
}

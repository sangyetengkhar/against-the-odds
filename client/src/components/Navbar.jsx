import { useState } from 'react';
import { NavLink, useLocation, useNavigate } from 'react-router-dom';
import { Menu, X } from 'lucide-react';
import Logo from './Logo.jsx';
import { useAuth } from '../context/AuthContext.jsx';

// Button variants for the dark bar.
const DARK_GHOST = 'btn text-charcoal-muted hover:bg-charcoal-soft hover:text-white';
const DARK_OUTLINE = 'btn border border-white/20 text-white hover:bg-charcoal-soft';

const LINKS = [
  { to: '/dashboard', label: 'Matches' },
  { to: '/predictions', label: 'My predictions' },
];

// Desktop links: the active page gets a thin accent underline aligned with the header's bottom border.
function DesktopLink({ to, label }) {
  return (
    <NavLink
      to={to}
      className={({ isActive }) =>
        `relative flex h-14 items-center px-3 text-sm font-medium transition-colors ${
          isActive ? 'text-white after:absolute after:inset-x-3 after:bottom-0 after:h-0.5 after:bg-accent' : 'text-charcoal-muted hover:text-white'
        }`
      }
    >
      {label}
    </NavLink>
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
    <header className="sticky top-0 z-40 border-b border-charcoal bg-charcoal">
      <nav className="container-page flex h-14 items-center gap-6" aria-label="Main">
        <Logo />

        <div className="hidden items-center md:flex">
          {LINKS.map((link) => (
            <DesktopLink key={link.to} {...link} />
          ))}
        </div>

        <div className="ml-auto hidden items-center gap-1 md:flex">
          {isAuthenticated ? (
            <>
              <span className="flex items-center gap-2 pr-2 text-sm text-charcoal-muted">
                <span className="grid h-7 w-7 place-items-center rounded-full bg-charcoal-soft text-xs font-semibold text-white" aria-hidden="true">
                  {user.name[0].toUpperCase()}
                </span>
                <span className="max-w-36 truncate">{user.name}</span>
              </span>
              <button type="button" onClick={handleLogout} className={DARK_GHOST}>
                Log out
              </button>
            </>
          ) : (
            <>
              <NavLink to="/login" className={DARK_GHOST}>
                Log in
              </NavLink>
              <NavLink to="/register" className="btn-primary">
                Sign up
              </NavLink>
            </>
          )}
        </div>

        <button
          type="button"
          className={`${DARK_GHOST} -mr-2 ml-auto px-2 md:hidden`}
          aria-expanded={open}
          aria-controls="mobile-menu"
          aria-label={open ? 'Close menu' : 'Open menu'}
          onClick={() => setOpen(!open)}
        >
          {open ? <X size={20} /> : <Menu size={20} />}
        </button>
      </nav>

      {open && (
        <div id="mobile-menu" className="border-t border-white/10 md:hidden">
          <div className="container-page flex flex-col py-2">
            {LINKS.map((link) => (
              <NavLink
                key={link.to}
                to={link.to}
                className={({ isActive }) => `rounded-md px-2 py-2.5 text-[15px] font-medium ${isActive ? 'text-white' : 'text-charcoal-muted hover:text-white'}`}
              >
                {link.label}
              </NavLink>
            ))}
            <div className="mt-2 flex items-center gap-2 border-t border-white/10 pt-3 pb-1">
              {isAuthenticated ? (
                <>
                  <p className="flex-1 truncate px-2 text-sm text-charcoal-muted">Signed in as {user.name}</p>
                  <button type="button" onClick={handleLogout} className={DARK_OUTLINE}>
                    Log out
                  </button>
                </>
              ) : (
                <>
                  <NavLink to="/login" className={`${DARK_OUTLINE} flex-1`}>
                    Log in
                  </NavLink>
                  <NavLink to="/register" className="btn-primary flex-1">
                    Sign up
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

import { Outlet, useLocation } from 'react-router-dom';
import { useEffect } from 'react';
import Navbar from '../components/Navbar.jsx';
import { LogoMark } from '../components/Logo.jsx';
import { useProvider } from '../hooks/useProvider.js';

// Data attribution for the active provider (football-data.org's terms ask for this exact wording).
function Attribution({ provider }) {
  if (!provider) return 'Football data from a third-party provider.';
  if (!provider.url) return `${provider.attribution}.`;
  return (
    <>
      <a href={provider.url} target="_blank" rel="noreferrer" className="underline decoration-pitch-600 underline-offset-2 hover:text-ink">
        {provider.attribution}
      </a>
      .
    </>
  );
}

function Footer() {
  const provider = useProvider();
  return (
    <footer className="mt-20 border-t border-pitch-700">
      <div className="container-page flex flex-col gap-4 py-8 text-sm text-muted sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-2.5">
          <LogoMark className="h-6 w-6" />
          <span>
            <span className="font-display font-bold tracking-tight text-ink uppercase">Against the Odds</span> — Predict the unpredictable.
          </span>
        </div>
        <p className="max-w-lg text-xs leading-relaxed sm:text-right">
          <Attribution provider={provider} /> Club names and crests belong to their respective owners. Predictions are statistical estimates for entertainment and analysis — this is not a
          betting service.
        </p>
      </div>
    </footer>
  );
}

// Shared page frame: skip link, navigation, main content and footer.
export default function AppLayout() {
  const { pathname } = useLocation();
  // Block body on purpose: newer browsers return a Promise from scrollTo, and effects may only return a cleanup function.
  useEffect(() => {
    window.scrollTo(0, 0);
  }, [pathname]);

  return (
    <div className="flex min-h-screen flex-col">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50 focus:rounded-md focus:bg-lime focus:px-4 focus:py-2 focus:text-pitch-900"
      >
        Skip to content
      </a>
      <Navbar />
      <main id="main" className="flex-1">
        <Outlet />
      </main>
      <Footer />
    </div>
  );
}

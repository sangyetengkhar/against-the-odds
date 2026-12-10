import { Outlet, useLocation } from 'react-router-dom';
import { useEffect } from 'react';
import Navbar from '../components/Navbar.jsx';
import { useProvider } from '../hooks/useProvider.js';

// Data attribution for the active provider (football-data.org's terms ask for this exact wording).
function Attribution({ provider }) {
  if (!provider) return 'Football data from a third-party provider.';
  if (!provider.url) return `${provider.attribution}.`;
  return (
    <>
      <a href={provider.url} target="_blank" rel="noreferrer" className="text-muted underline decoration-pitch-600 underline-offset-2 hover:text-ink">
        {provider.attribution}
      </a>
      .
    </>
  );
}

function Footer() {
  const provider = useProvider();
  return (
    <footer className="mt-16 border-t border-pitch-700">
      <div className="container-page flex flex-col gap-2 py-6 text-[13px] leading-relaxed text-subtle sm:flex-row sm:justify-between sm:gap-8">
        <p className="shrink-0">
          <span className="font-display font-bold tracking-tight text-muted uppercase">Against the Odds</span> · Predict the unpredictable.
        </p>
        <p className="max-w-xl sm:text-right">
          <Attribution provider={provider} /> Club names and crests belong to their respective owners. Forecasts are statistical
          estimates, not betting advice.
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

import { Link } from 'react-router-dom';

export default function NotFoundPage() {
  return (
    <div className="container-page flex flex-col items-center py-24 text-center">
      <p className="stat-number text-[4rem] leading-none text-subtle">404</p>
      <h1 className="page-title mt-4">Page not found</h1>
      <p className="mt-2 max-w-sm text-muted">The page you were looking for doesn’t exist or has moved.</p>
      <Link to="/dashboard" className="btn-primary mt-6">
        Go to matches
      </Link>
    </div>
  );
}

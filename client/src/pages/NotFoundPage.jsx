import { Link } from 'react-router-dom';

export default function NotFoundPage() {
  return (
    <div className="container-page flex flex-col items-center py-24 text-center">
      <p className="stat-number text-8xl text-lime">404</p>
      <h1 className="mt-2 text-4xl">Off the pitch</h1>
      <p className="mt-3 max-w-sm text-muted">The page you were looking for doesn’t exist or has moved.</p>
      <Link to="/dashboard" className="btn-primary mt-8">Go to fixtures</Link>
    </div>
  );
}

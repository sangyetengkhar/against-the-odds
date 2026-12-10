import { lazy, Suspense } from 'react';
import { Route, Routes } from 'react-router-dom';
import AppLayout from './layouts/AppLayout.jsx';
import ProtectedRoute from './components/ProtectedRoute.jsx';
import { Spinner } from './components/States.jsx';
import LandingPage from './pages/LandingPage.jsx';
import DashboardPage from './pages/DashboardPage.jsx';
import AuthPage from './pages/AuthPage.jsx';
import PredictionsPage from './pages/PredictionsPage.jsx';
import NotFoundPage from './pages/NotFoundPage.jsx';

// The match page bundles the charting library, so load it only when needed.
const MatchDetailsPage = lazy(() => import('./pages/MatchDetailsPage.jsx'));

export default function App() {
  return (
    <Routes>
      <Route element={<AppLayout />}>
        <Route path="/" element={<LandingPage />} />
        <Route path="/dashboard" element={<DashboardPage />} />
        <Route
          path="/matches/:id"
          element={
            <Suspense fallback={<div className="container-page py-24 text-center"><Spinner label="Loading match" /></div>}>
              <MatchDetailsPage />
            </Suspense>
          }
        />
        <Route
          path="/predictions"
          element={
            <ProtectedRoute>
              <PredictionsPage />
            </ProtectedRoute>
          }
        />
        <Route path="/login" element={<AuthPage mode="login" key="login" />} />
        <Route path="/register" element={<AuthPage mode="register" key="register" />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}

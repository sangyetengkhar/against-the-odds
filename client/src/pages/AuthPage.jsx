// Login and registration share one layout; `mode` decides which form is shown.
import { useState } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { Eye, EyeOff } from 'lucide-react';
import { useAuth } from '../context/AuthContext.jsx';
import { LogoMark } from '../components/Logo.jsx';

function Field({ id, label, error, hint, children }) {
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-[13px] font-medium text-muted">
        {label}
      </label>
      {children}
      {error ? (
        <p id={`${id}-error`} className="mt-1.5 text-sm text-danger">{error}</p>
      ) : (
        hint && <p id={`${id}-hint`} className="mt-1.5 text-[13px] text-subtle">{hint}</p>
      )}
    </div>
  );
}

export default function AuthPage({ mode }) {
  const isRegister = mode === 'register';
  const { login, register, isAuthenticated } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const redirectTo = location.state?.from || (isRegister ? '/dashboard' : '/predictions');

  const [form, setForm] = useState({ name: '', email: '', password: '' });
  const [errors, setErrors] = useState({});
  const [formError, setFormError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [showPassword, setShowPassword] = useState(false);

  if (isAuthenticated) return <Navigate to={redirectTo} replace />;

  const update = (field) => (event) => setForm((f) => ({ ...f, [field]: event.target.value }));

  // Quick checks in the browser; the server validates everything again.
  function validate() {
    const next = {};
    if (isRegister && form.name.trim().length < 2) next.name = 'Name must be at least 2 characters';
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(form.email.trim())) next.email = 'Enter a valid email address';
    if (isRegister) {
      if (form.password.length < 8) next.password = 'Use at least 8 characters';
      else if (!/[A-Za-z]/.test(form.password) || !/\d/.test(form.password)) next.password = 'Include at least one letter and one number';
    } else if (!form.password) next.password = 'Password is required';
    return next;
  }

  async function handleSubmit(event) {
    event.preventDefault();
    setFormError('');
    const clientErrors = validate();
    setErrors(clientErrors);
    if (Object.keys(clientErrors).length) return;

    setSubmitting(true);
    try {
      if (isRegister) await register({ name: form.name.trim(), email: form.email.trim(), password: form.password });
      else await login({ email: form.email.trim(), password: form.password });
      navigate(redirectTo, { replace: true });
    } catch (error) {
      setErrors(error.details || {});
      setFormError(error.message);
      setSubmitting(false);
    }
  }

  const describedBy = (field) => (errors[field] ? `${field}-error` : undefined);

  return (
    <div className="container-page flex min-h-[calc(100vh-3.5rem)] items-start justify-center py-12 sm:items-center">
      <div className="w-full max-w-sm">
        <LogoMark className="h-9 w-9 text-charcoal" />
        <h1 className="page-title mt-5">{isRegister ? 'Create your account' : 'Log in'}</h1>
        <p className="mt-1.5 text-sm text-muted">
          {isRegister
            ? 'Save your own predictions and see how they compare with the model.'
            : 'Welcome back. Pick up where you left off.'}
        </p>

        <form onSubmit={handleSubmit} noValidate className="mt-7 space-y-4">
          {formError && (
            <p role="alert" className="rounded-(--radius-control) border border-danger/40 bg-danger/10 px-3 py-2 text-sm text-danger">
              {formError}
            </p>
          )}
          {isRegister && (
            <Field id="name" label="Name" error={errors.name}>
              <input
                id="name"
                className="input"
                autoComplete="name"
                value={form.name}
                onChange={update('name')}
                aria-invalid={Boolean(errors.name)}
                aria-describedby={describedBy('name')}
              />
            </Field>
          )}
          <Field id="email" label="Email" error={errors.email}>
            <input
              id="email"
              type="email"
              className="input"
              autoComplete="email"
              value={form.email}
              onChange={update('email')}
              aria-invalid={Boolean(errors.email)}
              aria-describedby={describedBy('email')}
            />
          </Field>
          <Field id="password" label="Password" error={errors.password} hint={isRegister ? 'At least 8 characters, with a letter and a number.' : undefined}>
            <div className="relative">
              <input
                id="password"
                type={showPassword ? 'text' : 'password'}
                className="input pr-11"
                autoComplete={isRegister ? 'new-password' : 'current-password'}
                value={form.password}
                onChange={update('password')}
                aria-invalid={Boolean(errors.password)}
                aria-describedby={describedBy('password') || (isRegister ? 'password-hint' : undefined)}
              />
              <button
                type="button"
                className="absolute inset-y-0 right-0 grid w-10 place-items-center rounded-r-(--radius-control) text-subtle hover:text-ink"
                onClick={() => setShowPassword((v) => !v)}
                aria-label={showPassword ? 'Hide password' : 'Show password'}
                aria-pressed={showPassword}
              >
                {showPassword ? <EyeOff size={17} aria-hidden="true" /> : <Eye size={17} aria-hidden="true" />}
              </button>
            </div>
          </Field>
          <button type="submit" className="btn-primary w-full" disabled={submitting}>
            {submitting ? (isRegister ? 'Creating account…' : 'Logging in…') : isRegister ? 'Create account' : 'Log in'}
          </button>
        </form>

        <p className="mt-6 border-t border-line pt-5 text-sm text-muted">
          {isRegister ? 'Already have an account? ' : 'New here? '}
          <Link to={isRegister ? '/login' : '/register'} state={location.state} className="font-medium text-ink underline-offset-4 hover:underline">
            {isRegister ? 'Log in' : 'Create an account'}
          </Link>
        </p>
      </div>
    </div>
  );
}

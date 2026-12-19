import React, { useState } from 'react';
import { Lock, LogIn, UserPlus, AlertCircle, RefreshCw } from 'lucide-react';
import { loginUser, registerUser } from '../services/api';

interface AuthUser {
  id: number;
  username: string;
  email?: string;
  role: string;
}

interface AuthModalProps {
  bootstrapAvailable: boolean;
  onAuthenticated: (user: AuthUser) => void;
}

export const AuthModal: React.FC<AuthModalProps> = ({
  bootstrapAvailable,
  onAuthenticated,
}) => {
  const [mode, setMode] = useState<'login' | 'register'>(
    bootstrapAvailable ? 'register' : 'login',
  );
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [email, setEmail] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const res =
        mode === 'register'
          ? await registerUser({
              username: username.trim(),
              password,
              email: email.trim() || undefined,
            })
          : await loginUser({ username: username.trim(), password });
      if (res?.user) {
        onAuthenticated(res.user);
      }
    } catch (err: any) {
      setError(
        err?.response?.data?.detail || err?.message || 'Authentication failed.',
      );
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-[#eef2f7] flex items-center justify-center p-6">
      <div className="clay-card max-w-md w-full p-8 space-y-6">
        <div className="flex items-center gap-3">
          <div className="w-12 h-12 rounded-2xl bg-gradient-to-tr from-indigo-600 to-cyan-500 text-white flex items-center justify-center shadow-md">
            <Lock className="w-6 h-6" />
          </div>
          <div>
            <h1 className="text-xl font-black text-slate-800">
              FinIntel Security Gate
            </h1>
            <p className="text-xs text-slate-500">
              {bootstrapAvailable
                ? 'Create the initial administrator account to continue.'
                : 'Sign in with your FinIntel credentials.'}
            </p>
          </div>
        </div>

        <div className="clay-card-inset p-1 flex gap-1">
          <button
            type="button"
            onClick={() => {
              setMode('login');
              setError(null);
            }}
            className={`flex-1 py-2 rounded-xl text-xs font-bold flex items-center justify-center gap-1.5 transition-all ${
              mode === 'login'
                ? 'bg-white text-indigo-700 shadow-sm'
                : 'text-slate-500 hover:text-slate-800'
            }`}
          >
            <LogIn className="w-3.5 h-3.5" /> Sign In
          </button>
          <button
            type="button"
            onClick={() => {
              setMode('register');
              setError(null);
            }}
            className={`flex-1 py-2 rounded-xl text-xs font-bold flex items-center justify-center gap-1.5 transition-all ${
              mode === 'register'
                ? 'bg-white text-indigo-700 shadow-sm'
                : 'text-slate-500 hover:text-slate-800'
            }`}
          >
            <UserPlus className="w-3.5 h-3.5" /> Register
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label className="block text-xs font-bold text-slate-600 mb-1.5">
              Username
            </label>
            <input
              type="text"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="e.g. analyst_lead"
              autoComplete="username"
              className="w-full clay-input text-sm font-medium"
              required
            />
          </div>

          {mode === 'register' && (
            <div>
              <label className="block text-xs font-bold text-slate-600 mb-1.5">
                Email (Optional)
              </label>
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="name@company.com"
                autoComplete="email"
                className="w-full clay-input text-sm font-medium"
              />
            </div>
          )}

          <div>
            <label className="block text-xs font-bold text-slate-600 mb-1.5">
              Password
            </label>
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder={
                mode === 'register'
                  ? 'Min 8 chars (upper, lower, digit/symbol) or 12+ chars'
                  : 'Enter your password'
              }
              autoComplete={mode === 'register' ? 'new-password' : 'current-password'}
              className="w-full clay-input text-sm font-medium"
              required
            />
          </div>

          {error && (
            <div className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-xs flex items-center gap-2">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="w-full clay-btn clay-btn-primary py-3 font-bold text-sm"
          >
            {loading ? (
              <>
                <RefreshCw className="w-4 h-4 animate-spin" /> Authenticating...
              </>
            ) : mode === 'register' ? (
              'Create Account & Sign In'
            ) : (
              'Sign In'
            )}
          </button>
        </form>
      </div>
    </div>
  );
};

import { Suspense, useEffect, useState, type FormEvent } from 'react';
import { lazyRetry } from '@terrax/ui/chunks.ts';
import { apiUrl, request } from '@terrax/core/api.ts';
import { useAccount, type AccountTab } from '@terrax/ui/account.tsx';
import type { Project } from '../lib/project';
import { useToast } from '@terrax/ui/toast.tsx';

const HistoryPanel = lazyRetry(() => import('./account/HistoryPanel'));
const ProjectsPanel = lazyRetry(() => import('./account/ProjectsPanel'));
const AdminPanel = lazyRetry(() => import('./account/AdminPanel'));
const SecurityPanel = lazyRetry(() => import('./account/SecurityPanel'));

interface Props {
  /** The current boundary, target, reports, results on the map and preferences as a project document. */
  currentProject: () => Project;
  /** Opens a project document (as importing a .terrax.json file does). */
  applyProject: (p: Project, done: string, own: boolean) => Promise<boolean>;
  /** Saves a finished job's report into the Reports view. */
  saveReport: (title: string, datasetName: string, markdown: string) => void;
  /** As a full page (the server needs a sign-in before anything else), without a close button. */
  page?: boolean;
}

/** The forms of a signed-out user, shown in the small sign-in card. */
const AUTH_TABS: AccountTab[] = ['signin', 'signup', 'forgot', 'reset'];

const TAB_LABEL: Record<AccountTab, string> = {
  signin: 'Sign in',
  signup: 'Create account',
  forgot: 'Forgot password',
  reset: 'New password',
  history: 'History',
  projects: 'Projects',
  account: 'Account',
  admin: 'Admin',
};

export default function AccountDialog({ currentProject, applyProject, saveReport, page }: Props) {
  const acc = useAccount();
  const { me, user, dialog } = acc;
  const [tab, setTab] = useState<AccountTab>(dialog?.tab ?? 'signin');
  useEffect(() => {
    if (dialog?.tab) setTab(dialog.tab);
  }, [dialog?.tab]);
  const signedIn = Boolean(user);
  const tabs: AccountTab[] = signedIn
    ? ['history', 'projects', 'account', ...(user?.role === 'admin' ? (['admin'] as AccountTab[]) : [])]
    : [
        ...(me?.mode === 'required' ? [] : (['history'] as AccountTab[])),
        'signin',
        ...(me?.signup === 'open' ? (['signup'] as AccountTab[]) : []),
        ...(tab === 'forgot' || tab === 'reset' ? [tab] : []), // shown only while in use
      ];
  const active = tabs.includes(tab) ? tab : tabs[0];
  const close = () => acc.closeDialog(); // the full-page form has no close button, but signing in there clears any dialog asked for meanwhile
  const [codeStep, setCodeStep] = useState(false);

  if (!signedIn && AUTH_TABS.includes(active)) {
    const choose = active === 'signin' || active === 'signup';
    const card = (
      <div className={`auth-card${page ? ' account-page' : ''}`} role="dialog" aria-modal={!page} aria-labelledby="account-title">
        {!page && (
          <button type="button" className="icon-btn auth-close" aria-label="Close" onClick={close}>
            ×
          </button>
        )}
        <div className="auth-brand">
          <img src="./logo.svg" alt="" width={44} height={44} />
          <h2 id="account-title" className="brand-title">
            Terra<span className="brand-x">X</span>
          </h2>
        </div>
        {page && <p className="auth-lead">This TerraX server needs an account. Sign in{me?.signup === 'open' ? ' or create one' : ''} to continue.</p>}
        {dialog?.reason && <p className="notice">{dialog.reason}</p>}
        {choose && !codeStep && me?.signup === 'open' && (
          <div className="auth-switch" role="tablist" aria-label="Sign in or create an account">
            {(['signin', 'signup'] as const).map(t => (
              <button key={t} type="button" role="tab" id={`account-tab-${t}`} aria-selected={active === t} className={active === t ? 'on' : ''} onClick={() => setTab(t)}>
                {TAB_LABEL[t]}
              </button>
            ))}
          </div>
        )}
        {active === 'signin' && <SignInForm onDone={close} onForgot={() => setTab('forgot')} onCodeStep={setCodeStep} />}
        {active === 'signup' && <SignUpForm onDone={close} />}
        {active === 'forgot' && <ForgotForm onBack={() => setTab('signin')} />}
        {active === 'reset' && <ResetForm token={dialog?.token ?? ''} onDone={() => setTab('signin')} />}
        {choose && !codeStep && !page && (
          <p className="auth-foot">
            {active === 'signin' ? 'No account? ' : ''}
            <button type="button" id="auth-guest" className="auth-link" onClick={close}>
              Continue as a guest
            </button>
          </p>
        )}
      </div>
    );
    if (page) return <div className="login-wrapper">{card}</div>;
    return (
      <div className="modal-backdrop modal-full auth-backdrop" onMouseDown={e => e.target === e.currentTarget && close()}>
        {card}
      </div>
    );
  }

  const body = (
    <div className={page ? 'login-panel account-page' : 'modal account-modal'} role="dialog" aria-modal={!page} aria-labelledby="account-title">
      <div className="modal-head">
        <h2 id="account-title">{page ? 'TERRAX' : signedIn ? user!.email : 'Your TerraX account'}</h2>
        {!page && (
          <button type="button" className="icon-btn" aria-label="Close" onClick={close}>
            ×
          </button>
        )}
      </div>
      {page && <p className="field-hint">This TerraX server needs an account. Sign in{me?.signup === 'open' ? ' or create one' : ''} to continue.</p>}
      {dialog?.reason && (!signedIn || dialog.tab === 'account') && <p className="notice">{dialog.reason}</p>}
      {signedIn && me?.verifyEmail && !user!.emailVerified && <VerifyBanner />}
      <div className="view-toggles account-tabs" role="tablist">
        {tabs.map(t => (
          <button key={t} type="button" role="tab" id={`account-tab-${t}`} aria-selected={active === t} className={active === t ? 'active' : ''} onClick={() => setTab(t)}>
            {TAB_LABEL[t]}
          </button>
        ))}
      </div>
      <div className="account-body">
        <Suspense fallback={<div className="loading-block">Loading…</div>}>
          {active === 'history' && <HistoryPanel saveReport={saveReport} guest={!signedIn} />}
          {active === 'projects' && <ProjectsPanel currentProject={currentProject} applyProject={applyProject} />}
          {active === 'account' && <AccountPanel />}
          {active === 'admin' && <AdminPanel />}
        </Suspense>
      </div>
    </div>
  );
  if (page) return <div className="login-wrapper">{body}</div>;
  return (
    <div className="modal-backdrop modal-full" onMouseDown={e => e.target === e.currentTarget && close()}>
      {body}
    </div>
  );
}

function SignInForm({ onDone, onForgot, onCodeStep }: { onDone: () => void; onForgot: () => void; onCodeStep: (on: boolean) => void }) {
  const { signIn, me } = useAccount();
  const notify = useToast();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [remember, setRemember] = useState(true);
  const [code, setCode] = useState<string | null>(null); // null until the server asks for the second factor
  const [recovery, setRecovery] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toCode = (on: boolean) => {
    setCode(on ? '' : null);
    setRecovery(false);
    setError(null);
    onCodeStep(on);
  };
  useEffect(() => () => onCodeStep(false), [onCodeStep]);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await signIn(email, password, code ?? undefined, remember);
      if ('twoFactor' in r) {
        toCode(true);
        return;
      }
      notify(`Signed in as ${r.user?.email}.${r.claimed ? ` Your ${r.claimed} upload${r.claimed === 1 ? '' : 's'} and analyses from this browser moved to your account.` : ''}`, 'success');
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign-in failed.');
    } finally {
      setBusy(false);
    }
  };
  if (code !== null)
    return (
      <form className="account-form auth-form" onSubmit={submit}>
        <div className="auth-step">
          <h3>{recovery ? 'Enter a recovery code' : 'Enter your code'}</h3>
          <p>{recovery ? 'Type one of the recovery codes you saved when you turned on two-step sign-in. Each works once.' : 'Open your authenticator app and type the 6-digit code for TerraX.'}</p>
        </div>
        <div className="auth-who">
          <span className="auth-avatar" aria-hidden="true">
            {email.slice(0, 2).toUpperCase()}
          </span>
          <span>
            {email}
            <small>Signing in</small>
          </span>
        </div>
        <CodeInput value={code} onChange={setCode} recovery={recovery} />
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
        <button type="submit" id="signin-submit" className="btn btn-primary auth-primary" disabled={busy || !code.trim() || (!recovery && /^\d{0,5}$/.test(code))}>
          {busy ? 'Checking…' : 'Verify'}
        </button>
        <p className="auth-foot">
          {recovery ? 'Have your phone? ' : 'Lost your phone? '}
          <button type="button" id="signin-recovery" className="auth-link" onClick={() => (setRecovery(r => !r), setCode(''))}>
            {recovery ? 'Use the 6-digit code' : 'Use a recovery code'}
          </button>
          {' · '}
          <button type="button" className="auth-link" onClick={() => toCode(false)}>
            Back
          </button>
        </p>
      </form>
    );
  return (
    <form className="account-form auth-form" onSubmit={submit}>
      <div className="input-group">
        <label htmlFor="signin-email">E-mail</label>
        <input id="signin-email" type="email" autoComplete="username" required value={email} onChange={e => setEmail(e.target.value)} />
      </div>
      <div className="input-group">
        <label htmlFor="signin-password">Password</label>
        <PasswordInput id="signin-password" autoComplete="current-password" value={password} onChange={setPassword} />
      </div>
      <div className="auth-row">
        <label className="auth-check">
          <input id="signin-remember" type="checkbox" checked={remember} onChange={e => setRemember(e.target.checked)} />
          Keep me signed in
        </label>
        {me?.mail && (
          <button type="button" id="signin-forgot" className="auth-link" onClick={onForgot}>
            Forgot password?
          </button>
        )}
      </div>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      <button type="submit" id="signin-submit" className="btn btn-primary auth-primary" disabled={busy}>
        {busy ? 'Signing in…' : 'Sign in'}
      </button>
      {!me?.mail && <p className="auth-hint">Forgot your password? An administrator of this server can set a new one.</p>}
      {me?.sso && (
        <>
          <div className="auth-or">or</div>
          <a id="signin-sso" className="btn auth-secondary" href={apiUrl('/api/auth/oidc/start')} target="_top">
            Continue with {me.sso.name}
          </a>
        </>
      )}
    </form>
  );
}

/** A password box with a Show/Hide button. */
function PasswordInput({ id, value, onChange, autoComplete, minLength, autoFocus }: { id: string; value: string; onChange: (v: string) => void; autoComplete: string; minLength?: number; autoFocus?: boolean }) {
  const [show, setShow] = useState(false);
  return (
    <div className="pw-field">
      <input id={id} type={show ? 'text' : 'password'} autoComplete={autoComplete} required minLength={minLength} autoFocus={autoFocus} value={value} onChange={e => onChange(e.target.value)} />
      <button type="button" className="pw-toggle" aria-controls={id} aria-pressed={show} aria-label={show ? 'Hide password' : 'Show password'} onClick={() => setShow(s => !s)}>
        {show ? 'Hide' : 'Show'}
      </button>
    </div>
  );
}

/** The second-factor code: six boxes for an authenticator code; a plain box for a recovery code (typed or pasted). */
function CodeInput({ value, onChange, recovery }: { value: string; onChange: (v: string) => void; recovery: boolean }) {
  const boxes = !recovery && /^\d{0,6}$/.test(value);
  if (!boxes)
    return (
      <div className="input-group">
        <label htmlFor="signin-code">Recovery code</label>
        <input id="signin-code" type="text" autoComplete="one-time-code" spellCheck={false} required autoFocus maxLength={32} value={value} onChange={e => onChange(e.target.value)} />
      </div>
    );
  return (
    <div className="code-boxes">
      <input
        id="signin-code"
        className="code-input"
        type="text"
        inputMode="numeric"
        autoComplete="one-time-code"
        aria-label="6-digit code from your authenticator app"
        required
        autoFocus
        maxLength={32}
        value={value}
        onChange={e => onChange(e.target.value.replace(/\s/g, ''))}
      />
      {Array.from({ length: 6 }, (_, i) => (
        <span key={i} className={`code-box${i === Math.min(value.length, 5) ? ' active' : ''}`} aria-hidden="true">
          {value[i] ?? ''}
        </span>
      ))}
    </div>
  );
}

/** 0–4 from length and the mix of character kinds: a guide while typing, not a measure of how hard a password is to guess. */
function passwordScore(p: string): number {
  if (!p) return 0;
  const kinds = [/[a-z]/, /[A-Z]/, /\d/, /[^A-Za-z0-9]/].filter(r => r.test(p)).length;
  return Math.min(4, Number(p.length >= 8) + Number(p.length >= 12) + Number(p.length >= 16) + Number(kinds >= 3));
}

function ForgotForm({ onBack }: { onBack: () => void }) {
  const [email, setEmail] = useState('');
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await request('/api/auth/forgot', { method: 'POST', json: { email } });
      setSent(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The link could not be sent.');
    } finally {
      setBusy(false);
    }
  };
  if (sent)
    return (
      <div className="account-form auth-form" id="forgot-sent">
        <p>If {email} has an account here, a link to choose a new password is on its way. It works once, for one hour.</p>
        <button type="button" className="btn" onClick={onBack}>
          Back to sign-in
        </button>
      </div>
    );
  return (
    <form className="account-form auth-form" onSubmit={submit}>
      <div className="auth-step">
        <h3>Reset your password</h3>
        <p>Enter the address of your account and TerraX e-mails you a link to choose a new password.</p>
      </div>
      <label className="input-group">
        <span>E-mail</span>
        <input id="forgot-email" type="email" autoComplete="username" required value={email} onChange={e => setEmail(e.target.value)} />
      </label>
      {error && <p className="form-error" role="alert">{error}</p>}
      <button type="submit" id="forgot-submit" className="btn btn-primary auth-primary" disabled={busy}>
        {busy ? 'Sending…' : 'Send the link'}
      </button>
      <p className="auth-foot">
        <button type="button" className="auth-link" onClick={onBack}>
          Back to sign-in
        </button>
      </p>
    </form>
  );
}

function ResetForm({ token, onDone }: { token: string; onDone: () => void }) {
  const notify = useToast();
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await request<{ email: string }>('/api/auth/reset', { method: 'POST', json: { token, password } });
      notify(`New password set for ${r.email}. Every device was signed out; sign in with the new password.`, 'success');
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The password could not be set.');
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="account-form auth-form" onSubmit={submit}>
      <div className="auth-step">
        <h3>Choose a new password</h3>
        <p>At least 8 characters. Every device is signed out when it is set.</p>
      </div>
      <div className="input-group">
        <label htmlFor="reset-password">New password</label>
        <PasswordInput id="reset-password" autoComplete="new-password" minLength={8} autoFocus value={password} onChange={setPassword} />
      </div>
      {error && <p className="form-error" role="alert">{error}</p>}
      <button type="submit" id="reset-submit" className="btn btn-primary auth-primary" disabled={busy || !token}>
        {busy ? 'Saving…' : 'Set the new password'}
      </button>
    </form>
  );
}

function VerifyBanner() {
  const { user } = useAccount();
  const notify = useToast();
  const [busy, setBusy] = useState(false);
  const resend = async () => {
    setBusy(true);
    try {
      await request('/api/auth/verify/resend', { method: 'POST', json: {} });
      notify(`A new confirmation link was sent to ${user?.email}.`, 'success');
    } catch (err) {
      notify(err instanceof Error ? err.message : 'The link could not be sent.', 'error');
    } finally {
      setBusy(false);
    }
  };
  return (
    <p className="notice" id="verify-banner">
      Confirm your address to start working: open the link sent to {user?.email}.{' '}
      <button type="button" className="btn-link" disabled={busy} onClick={resend}>
        Send a new link
      </button>
    </p>
  );
}

function SignUpForm({ onDone }: { onDone: () => void }) {
  const { signUp } = useAccount();
  const notify = useToast();
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await signUp(email, password, name);
      notify(`Account created.${r.verificationSent ? ` A link to confirm ${email} is on its way.` : ''}${r.claimed ? ` Your ${r.claimed} upload${r.claimed === 1 ? '' : 's'} and analyses from this browser are now in it.` : ''}`, 'success');
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The account could not be created.');
    } finally {
      setBusy(false);
    }
  };
  const score = passwordScore(password);
  return (
    <form className="account-form auth-form" onSubmit={submit}>
      <div className="input-group">
        <label htmlFor="signup-name">
          Name <span className="auth-muted">(optional, shown on reports)</span>
        </label>
        <input id="signup-name" type="text" autoComplete="name" maxLength={120} value={name} onChange={e => setName(e.target.value)} />
      </div>
      <div className="input-group">
        <label htmlFor="signup-email">E-mail</label>
        <input id="signup-email" type="email" autoComplete="username" required value={email} onChange={e => setEmail(e.target.value)} />
      </div>
      <div className="input-group">
        <label htmlFor="signup-password">Password</label>
        <PasswordInput id="signup-password" autoComplete="new-password" minLength={8} value={password} onChange={setPassword} />
        <div className="pw-meter" role="img" aria-label={`Length and mix of characters: ${score} of 4`}>
          {[1, 2, 3, 4].map(i => (
            <i key={i} className={i <= score ? 'on' : ''} />
          ))}
        </div>
        <p className={`auth-rule${password.length >= 8 ? ' ok' : ''}`}>{password.length >= 8 ? '✓' : '•'} At least 8 characters</p>
      </div>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      <button type="submit" id="signup-submit" className="btn btn-primary auth-primary" disabled={busy}>
        {busy ? 'Creating…' : 'Create account'}
      </button>
      <p className="auth-hint">Your analyses, uploads and projects are kept on this server and open on any device. Guest work in this browser moves into the new account.</p>
    </form>
  );
}

function AccountPanel() {
  const { user, signOut, refresh } = useAccount();
  const notify = useToast();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [del, setDel] = useState('');
  const [busy, setBusy] = useState(false);
  const run = async (fn: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try {
      await fn();
      notify(done, 'success');
    } catch (err) {
      notify(err instanceof Error ? err.message : 'That did not work.', 'error');
    } finally {
      setBusy(false);
    }
  };
  if (!user) return null;
  return (
    <div className="account-form">
      <p>
        Signed in as <strong>{user.email}</strong>
        {user.name ? ` (${user.name})` : ''}, {user.role === 'admin' ? 'administrator' : 'user'}. Account created {new Date(user.created * 1000).toLocaleDateString()}.
      </p>
      <button type="button" id="signout" className="btn" disabled={busy} onClick={() => run(signOut, 'Signed out.')}>
        Sign out
      </button>
      <SecurityPanel />
      <h3>Change password</h3>
      {!user.hasPassword && <p className="field-hint">You sign in with single sign-on. To add a password as well, use “Forgot your password?” on the sign-in form.</p>}
      <form
        hidden={!user.hasPassword}
        onSubmit={e => {
          e.preventDefault();
          run(async () => {
            await request('/api/auth/password', { method: 'POST', json: { current, new: next } });
            setCurrent('');
            setNext('');
            await refresh();
          }, 'Password changed. Other devices were signed out.');
        }}
      >
        <label className="input-group">
          <span>Current password</span>
          <input id="pw-current" type="password" autoComplete="current-password" required value={current} onChange={e => setCurrent(e.target.value)} />
        </label>
        <label className="input-group">
          <span>New password</span>
          <input id="pw-new" type="password" autoComplete="new-password" required minLength={8} value={next} onChange={e => setNext(e.target.value)} />
        </label>
        <button type="submit" className="btn btn-small" disabled={busy}>
          Change password
        </button>
      </form>
      <h3>Delete account</h3>
      <p className="field-hint">Deletes your account with its uploads, results, history and projects from this server. Reports saved in this browser stay.</p>
      <form
        onSubmit={e => {
          e.preventDefault();
          if (!window.confirm('Delete your TerraX account and everything stored with it? This cannot be undone.')) return;
          run(async () => {
            await request('/api/auth/delete-account', { method: 'POST', json: { password: del } });
            await refresh();
          }, 'Your account was deleted.');
        }}
      >
        <label className="input-group">
          <span>{user.hasPassword ? 'Password' : 'Your e-mail address, to confirm'}</span>
          <input id="delete-password" type={user.hasPassword ? 'password' : 'email'} autoComplete={user.hasPassword ? 'current-password' : 'off'} required value={del} onChange={e => setDel(e.target.value)} />
        </label>
        <button type="submit" className="btn btn-small btn-danger" disabled={busy}>
          Delete my account
        </button>
      </form>
    </div>
  );
}

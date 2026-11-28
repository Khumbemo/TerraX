import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import ErrorBoundary from './components/ErrorBoundary';
import IntroGate from './components/IntroGate';
import { AccountProvider } from './lib/account';
import { installErrorReporting } from './lib/errorReport';
import { installChunkRecovery } from './lib/chunks';
import { PrefsProvider } from './lib/prefs';
import { ToastProvider } from './lib/toast';
import './index.css';

installErrorReporting();
installChunkRecovery();

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <PrefsProvider>
      <ToastProvider>
        <AccountProvider>
          <ErrorBoundary>
            <App />
            <IntroGate />
          </ErrorBoundary>
        </AccountProvider>
      </ToastProvider>
    </PrefsProvider>
  </StrictMode>,
);

// Offline support for the installed app; not in development or the sandboxed preview.
if (import.meta.env.PROD && 'serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register(`./sw.js?build=${__TERRAX_BUILD__}`).catch(err => console.warn('TerraX: offline support unavailable', err));
  });
}

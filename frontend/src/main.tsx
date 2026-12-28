import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import './tools';
import App from './App';
import ErrorBoundary from '@terrax/ui/ErrorBoundary.tsx';
import IntroGate from './components/IntroGate';
import { isPhone, showLandscape } from './phone';
import { AccountProvider } from '@terrax/ui/account.tsx';
import { installErrorReporting } from '@terrax/core/errorReport.ts';
import { installChunkRecovery } from '@terrax/ui/chunks.ts';
import { PrefsProvider } from '@terrax/ui/prefs.tsx';
import { ToastProvider } from '@terrax/ui/toast.tsx';
// The fonts are served with the app rather than from Google Fonts: a stylesheet imported from another site holds back
// the whole page until it arrives, so a slow connection to it left TerraX blank.
import '@fontsource/inter/400.css';
import '@fontsource/inter/500.css';
import '@fontsource/inter/600.css';
import '@fontsource/space-mono/400.css';
import '@fontsource/space-mono/700.css';
import './index.css';

installErrorReporting();
installChunkRecovery();

if (isPhone()) showLandscape();
else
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

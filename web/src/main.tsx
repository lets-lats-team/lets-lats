import { StrictMode, useState } from 'react';
import { SessionGate } from './features/auth/SessionGate';
import './features/auth/auth.css';
import { createRoot } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import App from './App';
import './styles/legacy.css';
import './styles/app.css';
import './styles/work.css';
import { initTheme } from './lib/theme';

initTheme();

function Workspace() {
  const [client] = useState(() => new QueryClient({
    defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: true, staleTime: 2_000 } },
  }));
  return <QueryClientProvider client={client}><App /></QueryClientProvider>;
}

function renderApp() {
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <SessionGate><Workspace /></SessionGate>
    </StrictMode>,
  );
}

async function start() {
  if (import.meta.env.VITE_API_MODE !== 'real') {
    const { worker } = await import('./api/mock/browser');
    await worker.start({ onUnhandledRequest: 'bypass', quiet: true });
  }
  renderApp();
}

void start().catch(() => {
  document.getElementById('root')!.textContent = '목 서버를 시작할 수 없습니다. localhost 또는 HTTPS에서 페이지를 다시 열어 주세요.';
});

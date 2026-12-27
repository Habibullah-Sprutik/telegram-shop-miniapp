import { StrictMode, Suspense, lazy } from 'react';
import { createRoot } from 'react-dom/client';
import './index.css';
import { App } from './App';

const AdminApp = lazy(() => import('./admin/AdminApp'));
const isAdminRoute = window.location.pathname.startsWith('/admin');

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {isAdminRoute ? (
      <Suspense
        fallback={
          <div className="min-h-dvh flex items-center justify-center bg-[#F7F6F4] text-xs text-zinc-500">
            Загрузка панели продавца...
          </div>
        }
      >
        <AdminApp />
      </Suspense>
    ) : (
      <App />
    )}
  </StrictMode>,
);

import { useLocation, NavLink, Navigate, Outlet, Route, Routes, useNavigate } from "react-router-dom";
import { useAuth } from "./auth/AuthContext";
import { LoadingState } from "./components/States";
import { DashboardPage } from "./pages/DashboardPage";
import { AssistantPage } from "./pages/AssistantPage";
import { IntegrationsPage } from "./pages/IntegrationsPage";
import { CalendarPage } from "./pages/CalendarPage";
import { LoginPage } from "./pages/LoginPage";
import { MeetingDetailPage } from "./meetings/MeetingDetailPage";
import { MeetingsPage } from "./meetings/MeetingsPage";
import { SourcePage } from "./pages/SourcePage";
import { NotificationsPage } from "./telegram/NotificationsPage";
import { SemanticSearchPage } from "./pages/SemanticSearchPage";

import { SettingsPage } from "./pages/SettingsPage";

function ProtectedLayout() {
  const auth = useAuth();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const routes = [
    ["/", "Приоритеты"], ["/calendar", "Календарь"], ["/search", "Поиск"],
    ["/assistant", "AI-ассистент"], ["/meetings", "Встречи"],
    ["/integrations", "Интеграции"], ["/notifications", "Уведомления"], ["/settings", "Настройки"],
  ];
  const section = routes.find(([path]) => pathname === path || pathname.startsWith(path + "/"))?.[0];

  if (auth.loading) return <main className="page-shell"><LoadingState label="Проверяем сессию…" /></main>;
  if (!auth.user) return <Navigate to="/login" replace />;

  async function logout() {
    await auth.logout();
    navigate("/login", { replace: true });
  }

  return (
    <>
      <header className="app-header">
        <a className="brand" href="/">AI Executive Co-pilot</a>
        <nav className="main-nav" aria-label="Основная навигация">
          {routes.map(([path, label]) => <NavLink key={path} to={path} end={path === "/"}>{label}</NavLink>)}
          <select aria-label="Перейти в раздел" value={section ?? ""}
            onChange={(event) => navigate(event.target.value)}>
            {!section && <option value="" disabled>Источник</option>}
            {routes.map(([path, label]) => <option key={path} value={path}>{label}</option>)}
          </select>
        </nav>
        <div className="account-area">
          <span>{auth.user.email}</span>
          <button className="button button-secondary" onClick={() => void logout()} type="button">
            Выйти
          </button>
        </div>
      </header>
      <main className="page-shell"><Outlet key={JSON.stringify([auth.user.organization_id, auth.user.user_id, pathname])} /></main>
    </>
  );
}

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route element={<ProtectedLayout />}>
        <Route path="/settings" element={<SettingsPage />} />
        <Route index element={<DashboardPage />} />
        <Route path="/calendar" element={<CalendarPage />} />
        <Route path="/search" element={<SemanticSearchPage />} />
        <Route path="/assistant" element={<AssistantPage />} />
        <Route path="/meetings" element={<MeetingsPage />} />
        <Route path="/meetings/:recordingId" element={<MeetingDetailPage />} />
        <Route path="/integrations" element={<IntegrationsPage />} />
        <Route path="/notifications" element={<NotificationsPage />} />
        <Route path="/sources/:sourceId" element={<SourcePage />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

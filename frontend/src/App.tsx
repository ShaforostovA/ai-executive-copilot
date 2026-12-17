import { useEffect, useRef } from "react";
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

function ProtectedLayout() {
  const auth = useAuth();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const navigation = useRef<HTMLElement>(null);

  useEffect(() => {
    const nav = navigation.current;
    const active = nav?.querySelector<HTMLElement>('[aria-current="page"]');
    if (nav && active) {
      nav.scrollLeft = active.offsetLeft - (nav.clientWidth - active.offsetWidth) / 2;
    }
  }, [pathname, auth.loading]);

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
        <nav ref={navigation} className="main-nav" aria-label="Основная навигация">
          <NavLink to="/" end>Приоритеты</NavLink>
          <NavLink to="/calendar">Календарь</NavLink>
          <NavLink to="/search">Поиск</NavLink>
          <NavLink to="/assistant">AI-ассистент</NavLink>
          <NavLink to="/meetings">Встречи</NavLink>
          <NavLink to="/integrations">Интеграции</NavLink>
          <NavLink to="/notifications">Уведомления</NavLink>
        </nav>
        <div className="account-area">
          <span>{auth.user.email}</span>
          <button className="button button-secondary" onClick={() => void logout()} type="button">
            Выйти
          </button>
        </div>
      </header>
      <main className="page-shell"><Outlet /></main>
    </>
  );
}

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route element={<ProtectedLayout />}>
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

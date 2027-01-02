import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Navigate, NavLink, Outlet, useLocation, useNavigate } from 'react-router';
import { api, type Me } from '../lib/api';
import { useI18n } from '../lib/i18n';
import { gsap, reducedMotion } from '../lib/motion';
import type { Copy } from '../locales/vi';
import { homeFor, needsSetup, useChatConfig, useMe } from './session';
import { Avatar, Brand, ErrorAlert, Icon, LangSwitch, PageLoader, type IconName } from '../components/ui';

const TABS: Record<Me['role'], [string, keyof Copy['nav'], IconName][]> = {
  admin: [['/admin', 'teachers', 'users']],
  teacher: [['/classes', 'classes', 'book'], ['/tests', 'tests', 'exam'], ['/assignments', 'assignments', 'pen']],
  student: [['/home', 'home', 'book'], ['/classes', 'classes', 'users'], ['/chatbot', 'chatbot', 'chat'], ['/exams', 'exam', 'exam']],
};

/** The red block glides to the active tab and sits flush against the logo plate. */
function TopNav({ role }: { role: Me['role'] }) {
  const { pathname } = useLocation();
  const { t, lang } = useI18n();
  const chatOpen = !!useChatConfig(role === 'student').data?.chatEnabled;
  const navRef = useRef<HTMLElement>(null);
  const blockRef = useRef<HTMLSpanElement>(null);
  const placed = useRef(false);

  useLayoutEffect(() => {
    const nav = navRef.current;
    const block = blockRef.current;
    if (!nav || !block) return;
    const place = (animate: boolean) => {
      const active = nav.querySelector<HTMLElement>('a.active');
      if (!active) {
        gsap.set(block, { autoAlpha: 0 });
        return;
      }
      const box = { x: active.offsetLeft, y: active.offsetTop, width: active.offsetWidth, height: active.offsetHeight, autoAlpha: 1 };
      if (animate && !reducedMotion()) gsap.to(block, { ...box, duration: 0.5, overwrite: true });
      else gsap.set(block, { ...box, overwrite: true });
    };
    place(placed.current);
    placed.current = true;
    const onResize = () => place(false);
    window.addEventListener('resize', onResize);
    document.fonts?.ready.then(() => place(false));
    return () => window.removeEventListener('resize', onResize);
  }, [pathname, role, lang, chatOpen]);

  return (
    <nav ref={navRef} className="top-nav" aria-label={t.nav.main}>
      <span ref={blockRef} className="top-block" aria-hidden="true" />
      {TABS[role].filter(([to]) => to !== '/chatbot' || chatOpen).map(([to, label, icon]) => (
        <NavLink key={to} to={to} viewTransition>
          <Icon name={icon} />
          <span>{t.nav[label]}</span>
        </NavLink>
      ))}
    </nav>
  );
}

/** Account chip that opens a small menu: profile, settings and log out live here, not in the bar. */
function UserMenu({ me, onLogout }: { me: Me; onLogout: () => void }) {
  const { t } = useI18n();
  const { pathname } = useLocation();
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(() => setOpen(false), [pathname]);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (!boxRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false);
        boxRef.current?.querySelector<HTMLButtonElement>('.top-user')?.focus();
      }
    };
    document.addEventListener('pointerdown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('pointerdown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const active = pathname.startsWith('/profile') || pathname.startsWith('/settings');
  return (
    <div className="user-menu" ref={boxRef}>
      <button
        type="button"
        className={`top-user${active ? ' active' : ''}`}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls="user-menu-list"
        onClick={() => setOpen((v) => !v)}
      >
        <Avatar name={me.displayName} url={me.avatarUrl} size={32} />
        <span className="top-user-text">
          <span className="user">{me.displayName}</span>
          <span className="top-role">{t.roles[me.role]}</span>
        </span>
      </button>
      {open && (
        <div className="user-menu-list" id="user-menu-list" role="menu">
          <NavLink role="menuitem" to="/profile" viewTransition>
            <Icon name="users" />
            <span>{t.nav.profile}</span>
          </NavLink>
          {me.role !== 'admin' && (
            <NavLink role="menuitem" to="/settings" viewTransition>
              <Icon name="settings" />
              <span>{t.nav.settings}</span>
            </NavLink>
          )}
          <button role="menuitem" type="button" className="user-menu-out" onClick={onLogout}>
            <Icon name="out" />
            <span>{t.nav.logout}</span>
          </button>
        </div>
      )}
    </div>
  );
}

export function Shell() {
  const me = useMe();
  const location = useLocation();
  const client = useQueryClient();
  const navigate = useNavigate();
  const { t } = useI18n();
  const logout = useMutation({
    mutationFn: () => api.post('/api/auth/logout'),
    networkMode: 'always', // offline it fails at once, never waits to be sent on reconnect
    onSuccess: () => {
      client.clear();
      window.location.replace('/login');
    },
  });
  // Signing out leaves the page first, so a page with unsaved text asks before the session ends.
  // Each click has its own mark: history keeps the entry, and going back to it must not sign out again.
  const [asked, setAsked] = useState<number>();
  const signingOut = asked !== undefined && location.state?.signOut === asked;
  const signOut = (home: string) => {
    const mark = Date.now();
    setAsked(mark);
    void navigate(home, { state: { signOut: mark } });
  };
  useEffect(() => {
    if (signingOut) setAsked(undefined);
    if (logout.isPending) return;
    if (signingOut) logout.mutate();
    else logout.reset(); // the message about a failed sign-out goes away with the page
  }, [location.key]);

  if (me.isPending) return <PageLoader />;
  // Only a first load can fail the page: a failed refetch must not hide what is on it.
  if (me.isError && !me.data) return <main className="page-error"><ErrorAlert error={me.error} /></main>;
  if (!me.data) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  // A new account answers the setup screens once before anything else.
  if (needsSetup(me.data)) return <Navigate to="/setup" replace />;

  if (signingOut || logout.isPending || logout.isSuccess) return <PageLoader />;
  // The exam room is the whole screen: no app bar, so nothing else competes during the test.
  if (location.pathname.startsWith('/exam/')) return <Outlet />;
  const { role } = me.data;
  const isClassHub = /^\/classes\/[^/]+/.test(location.pathname);
  return (
    <div className={`app${isClassHub ? ' app-hub' : ''}`}>
      <a className="skip" href="#content">{t.common.skip}</a>
      <header className="topbar">
        <Brand to={homeFor(role)} />
        <TopNav role={role} />
        <div className="top-tools">
          <LangSwitch />
          <UserMenu me={me.data} onLogout={() => signOut(homeFor(role))} />
        </div>
      </header>
      <main id="content" className={`page${isClassHub ? ' page-hub' : ''}`}>
        {logout.isError && <p className="alert" role="alert"><Icon name="close" /><span>{t.nav.logoutFailed}</span></p>}
        <Outlet />
      </main>
    </div>
  );
}

/** The Chatbot pages while the switch is on; otherwise its links lead home. */
export function ChatGate() {
  const config = useChatConfig();
  if (config.isPending) return <PageLoader />;
  return config.data?.chatEnabled ? <Outlet /> : <Navigate to="/home" replace />;
}

export function RoleGate({ roles }: { roles: Me['role'][] }) {
  const me = useMe();
  if (!me.data) return null;
  if (!roles.includes(me.data.role)) return <Navigate to={homeFor(me.data.role)} replace />;
  return <Outlet />;
}

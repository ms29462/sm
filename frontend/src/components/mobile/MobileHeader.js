import { useState } from 'react';
import NotificationBell from '@/components/ui/NotificationBell';
import ConfirmDialog from '@/components/ui/ConfirmDialog';
import LanguageSwitcher from '@/components/ui/LanguageSwitcher';
import { Link, useNavigate } from 'react-router-dom';
import { Button } from '@/components/ui/button';
import { useAuth } from '@/context/AuthContext';
import { useTranslation } from 'react-i18next';
import { Menu, X, Trophy, LogOut, ChevronRight, Home, User, Users, Heart, FileText, MessageCircle, GraduationCap, Flag, Building, Shield, Target, Briefcase, Activity, Settings } from 'lucide-react';

const getNavLinks = (t) => ({
  player: [
    { to: '/player/news', label: t('layout.news_feed') },
    { to: '/player/dashboard', label: t('layout.dashboard') },
    { to: '/player/profile', label: t('layout.my_profile') },
    { to: '/player/opportunities', label: t('layout.opportunities') },
    { to: '/player/applications', label: t('layout.my_applications') },
    { to: '/player/match-scores', label: t('layout.match_scores') },
    { to: '/player/kato', label: t('layout.college_fit') },
    { to: '/player/masterclass', label: t('layout.masterclass') },
    { to: '/player/agents', label: t('layout.agents') },
    { to: '/player/chats', label: t('layout.my_chats') },
  ],
  club: [
    { to: '/club/news', label: t('layout.news_feed') },
    { to: '/club/dashboard', label: t('layout.dashboard') },
    { to: '/club/profile', label: t('layout.my_profile') },
    { to: '/club/players', label: t('layout.browse_players') },
    { to: '/club/opportunities', label: t('layout.opportunities') },
    { to: '/club/applications', label: t('layout.applications') },
    { to: '/club/favorites', label: t('layout.favorites') },
    { to: '/club/pipeline', label: t('layout.pipeline') },
    { to: '/club/scouting', label: t('layout.scouting_hub') },
    { to: '/club/chats', label: t('layout.my_chats') },
  ],
  college: [
    { to: '/college/news', label: t('layout.news_feed') },
    { to: '/college/dashboard', label: t('layout.dashboard') },
    { to: '/college/profile', label: t('layout.my_profile') },
    { to: '/college/players', label: t('layout.browse_players') },
    { to: '/college/opportunities', label: t('layout.opportunities') },
    { to: '/college/applications', label: t('layout.applications') },
    { to: '/college/favorites', label: t('layout.favorites') },
    { to: '/college/pipeline', label: t('layout.pipeline') },
    { to: '/college/chats', label: t('layout.my_chats') },
  ],
  federation: [
    { to: '/federation/news', label: t('layout.news_feed') },
    { to: '/federation/dashboard', label: t('layout.dashboard') },
    { to: '/federation/profile', label: t('layout.my_profile') },
    { to: '/federation/players', label: t('layout.browse_players') },
    { to: '/federation/recommended', label: t('layout.recommended') },
    { to: '/federation/scouting', label: t('layout.scouting_hub') },
    { to: '/federation/teams', label: t('layout.team_groups') },
    { to: '/federation/favorites', label: t('layout.favorites') },
    { to: '/federation/opportunities', label: t('layout.opportunities') },
    { to: '/federation/applications', label: t('layout.applications') },
    { to: '/federation/pipeline', label: t('layout.pipeline') },
    { to: '/federation/chats', label: t('layout.my_chats') },
  ],
  agent: [
    { to: '/agent/news', label: t('layout.news_feed') },
    { to: '/agent/dashboard', label: t('layout.dashboard') },
    { to: '/agent/profile', label: t('layout.my_profile') },
    { to: '/agent/players', label: t('layout.players') },
    { to: '/agent/portfolio', label: t('layout.portfolio') },
    { to: '/agent/watchlist', label: t('layout.watchlist') },
    { to: '/agent/opportunities', label: t('layout.opportunities') },
    { to: '/agent/chats', label: t('layout.my_chats') },
  ],
  specialist: [
    { to: '/specialist/news', label: t('layout.news_feed') },
    { to: '/specialist/dashboard', label: t('layout.dashboard') },
    { to: '/specialist/profile', label: t('layout.my_profile') },
    { to: '/specialist/players', label: t('layout.players') },
    { to: '/specialist/favorites', label: t('layout.favorites') },
    { to: '/specialist/chats', label: t('layout.my_chats') },
  ],
  analyst: [
    { to: '/analyst/news', label: t('layout.news_feed') },
    { to: '/club/home', label: t('layout.dashboard') },
    { to: '/analyst/profile', label: t('layout.my_profile') },
    { to: '/analyst/players', label: t('layout.players_to_evaluate') },
    { to: '/analyst/browse', label: t('layout.browse_players') },
    { to: '/analyst/evaluations', label: t('layout.evaluations') },
    { to: '/analyst/scouting', label: t('layout.scouting_hub') },
  ],
  admin: [
    { to: '/admin/dashboard', label: t('layout.dashboard') },
    { to: '/admin/news', label: t('layout.news_feed') },
    { to: '/admin/players', label: t('layout.players') },
    { to: '/admin/opportunities', label: t('layout.opportunities') },
    { to: '/admin/masterclass', label: t('layout.masterclass') },
    { to: '/admin/chats', label: t('layout.my_chats') },
  ],
});

const getRoleLabel = (role) => {
  const labels = { player: 'Player', club: 'Club', federation: 'Federation', agent: 'Agent', specialist: 'Specialist', admin: 'Admin', college: 'College', analyst: 'Analyst' };
  return labels[role] || '';
};

const MobileHeader = ({ title, showMenu = true, children }) => {
  const [menuOpen, setMenuOpen] = useState(false);
  const [showLogoutConfirm, setShowLogoutConfirm] = useState(false);
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const { t } = useTranslation();

  const handleLogout = () => {
    logout();
    navigate('/');
    setMenuOpen(false);
  };

  const confirmLogout = () => setShowLogoutConfirm(true);

  const links = getNavLinks(t)[user?.role] || [];

  return (
    <>
      <header className="sticky top-0 z-40 bg-background/95 backdrop-blur-lg border-b border-border md:hidden" style={{paddingTop: "env(safe-area-inset-top)"}}>
        <div className="flex items-center justify-between h-14 px-4" style={{ paddingTop: 'env(safe-area-inset-top)' }}>
          <div className="flex items-center">
            <img src="/logo.png" alt="Soccer Match" className="h-7 w-auto" />
          </div>
          <div className="flex items-center gap-1">
            <LanguageSwitcher />
            {showMenu && (
              <button onClick={() => setMenuOpen(true)} className="p-2 text-foreground">
                <Menu className="w-6 h-6" />
              </button>
            )}
            <NotificationBell />
            <button onClick={confirmLogout} className="p-2 -mr-2 text-muted-foreground hover:text-destructive transition-colors">
              <LogOut className="w-5 h-5" />
            </button>
          </div>
        </div>
        {children}
      </header>

      {menuOpen && (
        <div className="fixed inset-0 z-50 md:hidden">
          <div className="absolute inset-0 bg-black/60 backdrop-blur-sm" onClick={() => setMenuOpen(false)} />
          <div className="absolute right-0 top-0 bottom-0 w-72 bg-background border-l border-border flex flex-col">
            {/* Header */}
            <div className="flex items-center justify-between p-4 border-b border-border" style={{ paddingTop: 'calc(env(safe-area-inset-top) + 16px)' }}>
              <div>
                <p className="font-heading font-bold">{user?.email?.split('@')[0]}</p>
                <p className="text-xs text-primary uppercase">{getRoleLabel(user?.role)}</p>
              </div>
              <button onClick={() => setMenuOpen(false)} className="p-2 -mr-2">
                <X className="w-5 h-5" />
              </button>
            </div>

            {/* Nav Links */}
            <nav className="flex-1 overflow-y-auto p-4 space-y-1">
              {links.map(link => (
                <Link key={link.to} to={link.to} onClick={() => setMenuOpen(false)}
                  className="flex items-center justify-between p-3 rounded-sm hover:bg-white/5 transition-colors text-sm">
                  <span>{link.label}</span>
                  <ChevronRight className="w-4 h-4 text-muted-foreground" />
                </Link>
              ))}
            </nav>

            {/* Language + Logout */}
            <div className="p-4 border-t border-border space-y-2" style={{ paddingBottom: 'calc(env(safe-area-inset-bottom) + 16px)' }}>
              <div className="flex justify-center">
                <LanguageSwitcher />
              </div>
              <Button variant="ghost" className="w-full justify-start text-destructive hover:text-destructive hover:bg-destructive/10" onClick={handleLogout}>
                <LogOut className="w-4 h-4 mr-3" />
                {t('layout.logout')}
              </Button>
            </div>
          </div>
        </div>
      )}
    <ConfirmDialog
        open={showLogoutConfirm}
        onOpenChange={setShowLogoutConfirm}
        title="Sign Out"
        description="Are you sure you want to sign out?"
        confirmLabel="Sign Out"
        confirmVariant="destructive"
        onConfirm={handleLogout}
      />
    </>
  );
};

export default MobileHeader;
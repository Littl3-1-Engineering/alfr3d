import { BrowserRouter as Router, useLocation, Link } from 'react-router-dom';
import { motion } from 'framer-motion';
import { useEffect, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { LogIn, LogOut } from 'lucide-react';
import AudioPlayer from './components/AudioPlayer';
import LoginModal from './components/LoginModal';
import OnboardingModal from './components/OnboardingModal';
import KanjiWisdom from './components/KanjiWisdom';
import ThemeSync from './components/ThemeSync';
import SignInRequired from './components/SignInRequired';
import UpdateBanner from './components/UpdateBanner';
import socket from './utils/socket';
import { getSetupStatus } from './utils/authStore';
import { useAuth } from './utils/useAuth';
import Nexus from './pages/Nexus';
import Domain from './pages/Domain';
import Matrix from './pages/Matrix';
import Profile from './pages/Profile';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5 * 60 * 1000,
      gcTime: 10 * 60 * 1000,
      refetchOnWindowFocus: false,
      retry: 1
    }
  }
});

function AppContent() {
  const location = useLocation();
  const { user, isAuthenticated, logout } = useAuth();
  const [loginModalOpen, setLoginModalOpen] = useState(false);
  const [onboardingModalOpen, setOnboardingModalOpen] = useState(false);
  const [setupStatus, setSetupStatus] = useState(null);
  const [updateBannerVisible, setUpdateBannerVisible] = useState(false);

  useEffect(() => {
    let cancelled = false;
    getSetupStatus()
      .then((status) => {
        if (cancelled) return;
        setSetupStatus(status);
        if (status.state !== 'claimed') setOnboardingModalOpen(true);
      })
      .catch(() => {
        // Best-effort -- if the check itself fails, fall back to the normal sign-in flow; a
        // real onboarding need will surface again on the next load.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const needsOnboarding = setupStatus?.state && setupStatus.state !== 'claimed';
  const openSignIn = () => (needsOnboarding ? setOnboardingModalOpen(true) : setLoginModalOpen(true));

  const getComponent = () => {
    switch (location.pathname) {
      case '/domain':
        return isAuthenticated
          ? <Domain />
          : <SignInRequired pageName="Domain" onSignIn={openSignIn} />;
      case '/matrix':
        return isAuthenticated
          ? <Matrix />
          : <SignInRequired pageName="Matrix" onSignIn={openSignIn} />;
      case '/profile':
        return isAuthenticated
          ? <Profile />
          : <SignInRequired pageName="Profile" onSignIn={openSignIn} />;
      default:
        // open_reads: this backend lets anyone on the network look without signing in.
        return isAuthenticated || setupStatus?.open_reads
          ? <Nexus />
          : <SignInRequired pageName="Nexus" onSignIn={openSignIn} />;
    }
  };

  return (
    // clip, not hidden: hidden makes this a scroll container, which stops position: sticky inside it.
    <div className="min-h-screen relative overflow-clip">
      <div className="fixed top-0 left-0 right-0 z-20">
        <nav className="bg-card/80 backdrop-blur-sm border-b border-primary/20">
          <div className="max-w-7xl mx-auto px-4 py-3 flex items-center justify-between">
            <div className="flex space-x-6">
              <Link to="/" className="text-primary hover:text-primary-hover transition-colors">Nexus</Link>
              {isAuthenticated && (
                <>
                  <Link to="/domain" className="text-primary hover:text-primary-hover transition-colors">Domain</Link>
                  <Link to="/matrix" className="text-primary hover:text-primary-hover transition-colors">Matrix</Link>
                </>
              )}
            </div>
            {isAuthenticated ? (
              <div className="flex items-center space-x-3">
                <Link
                  to="/profile"
                  className="text-sm text-text-secondary hover:text-primary transition-colors"
                >
                  {user.id} <span className="text-primary uppercase">{user.role}</span>
                </Link>
                <button
                  onClick={logout}
                  className="flex items-center space-x-1 text-sm text-text-secondary hover:text-primary transition-colors"
                  title="Sign Out"
                >
                  <LogOut className="w-4 h-4" />
                  <span>Sign Out</span>
                </button>
              </div>
            ) : (
              <button
                onClick={openSignIn}
                className="flex items-center space-x-1 text-sm text-primary hover:text-primary-hover transition-colors"
              >
                <LogIn className="w-4 h-4" />
                <span>Sign In</span>
              </button>
            )}
          </div>
        </nav>
        <UpdateBanner onVisibilityChange={setUpdateBannerVisible} />
      </div>
      <KanjiWisdom />
      <ThemeSync />
      <LoginModal isOpen={loginModalOpen} onClose={() => setLoginModalOpen(false)} />
      <OnboardingModal
        isOpen={onboardingModalOpen}
        onClose={() => setOnboardingModalOpen(false)}
        setupStatus={setupStatus}
        onSetupComplete={() => setSetupStatus((prev) => (prev ? { ...prev, state: 'claimed' } : prev))}
      />
      <motion.div
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        transition={{ duration: 1 }}
        className={`relative z-10 ${updateBannerVisible ? 'pt-28' : 'pt-16'}`}
      >
        {getComponent()}
      </motion.div>
    </div>
  );
}

function App() {

  useEffect(() => {
    document.body.classList.add('grid-bg');
    socket.connect();

    return () => {
      document.body.classList.remove('grid-bg');
      socket.close();
    };
  }, []);

  return (
    <QueryClientProvider client={queryClient}>
      <Router>
        <AudioPlayer />
        <AppContent />
      </Router>
    </QueryClientProvider>
  );
}

export default App;

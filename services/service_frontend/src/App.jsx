import { BrowserRouter as Router, useLocation } from 'react-router-dom';
import { motion } from 'framer-motion';
import { useEffect, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import AppNav, { BottomNav } from './components/AppNav';
import AudioPlayer from './components/AudioPlayer';
import LoginModal from './components/LoginModal';
import OnboardingModal from './components/OnboardingModal';
import KanjiWisdom from './components/KanjiWisdom';
import ThemeSync from './components/ThemeSync';
import SignInRequired from './components/SignInRequired';
import UpdateBanner from './components/UpdateBanner';
import socket from './utils/socket';
import { getRefreshToken, getSetupStatus, refresh } from './utils/authStore';
import { useAuth } from './utils/useAuth';
import { isSharedScreen } from './utils/sharedScreen';
import Home from './pages/Home';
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
  const { user, isAuthenticated } = useAuth();
  const [loginModalOpen, setLoginModalOpen] = useState(false);
  const [onboardingModalOpen, setOnboardingModalOpen] = useState(false);
  const [setupStatus, setSetupStatus] = useState(null);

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

  // A reload keeps only the refresh token, so for a moment nobody is signed in. Wait for that to
  // settle rather than flashing "Sign In Required" at somebody who is.
  const [resuming, setResuming] = useState(() => !isAuthenticated && Boolean(getRefreshToken()));
  useEffect(() => {
    if (resuming) refresh().finally(() => setResuming(false));
  }, [resuming]);

  const needsOnboarding = setupStatus?.state && setupStatus.state !== 'claimed';
  const openSignIn = () => (needsOnboarding ? setOnboardingModalOpen(true) : setLoginModalOpen(true));

  // open_reads: this backend lets anyone on the network look without signing in.
  const canLook = isAuthenticated || setupStatus?.open_reads;
  // Still holding a session that could not be renewed: the house is out of reach, not signed out,
  // and the home page says so.
  const isCutOff = !isAuthenticated && !resuming && Boolean(getRefreshToken());
  const isHome = !['/domain', '/matrix', '/profile', '/nexus'].includes(location.pathname);
  // A shared screen is for reading from across the room: no menu, nothing to press.
  const isWall = isHome && isSharedScreen();

  const getComponent = () => {
    if (resuming && !isAuthenticated) return <div aria-busy="true" className="min-h-screen" />;
    switch (location.pathname) {
      case '/domain':
        return isAuthenticated
          ? <Domain />
          : <SignInRequired pageName="House" onSignIn={openSignIn} />;
      case '/matrix':
        return isAuthenticated
          ? <Matrix />
          : <SignInRequired pageName="This page" onSignIn={openSignIn} />;
      case '/profile':
        return isAuthenticated
          ? <Profile />
          : <SignInRequired pageName="Profile" onSignIn={openSignIn} />;
      case '/nexus':
        return canLook
          ? <Nexus />
          : <SignInRequired pageName="The classic dashboard" onSignIn={openSignIn} />;
      default:
        // Keyed by person, so that nobody sees what was loaded for somebody else.
        return canLook || isCutOff
          ? <Home key={user?.id ?? 'anyone'} onSignIn={openSignIn} />
          : <SignInRequired pageName="Your home" onSignIn={openSignIn} />;
    }
  };

  return (
    // clip, not hidden: hidden makes this a scroll container, which stops position: sticky inside it.
    <div className="min-h-screen relative overflow-clip">
      {!isWall && <AppNav overlay={isHome} user={user} onSignIn={openSignIn} />}
      {!isWall && <UpdateBanner />}
      {/* The home page has its own place for the kanji; on a phone the menu is where this would sit. */}
      {!isHome && <div className="hidden md:block"><KanjiWisdom /></div>}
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
        className={`relative z-10 ${isWall || !isAuthenticated ? '' : 'pb-[72px] md:pb-0'}`}
      >
        {getComponent()}
      </motion.div>
      {!isWall && isAuthenticated && <BottomNav />}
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

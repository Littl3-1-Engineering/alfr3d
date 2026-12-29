import { Link, useLocation } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Clock3, House, LayoutGrid, Server, User } from 'lucide-react';
import PropTypes from 'prop-types';
import { API_BASE_URL } from '../config';
import { apiFetch } from '../utils/apiClient';
import './AppNav.css';

const PLACES = [
  { name: 'Home', to: '/', Icon: House },
  { name: 'House', to: '/domain', Icon: LayoutGrid },
  { name: 'Routines', to: '/matrix?tab=routines', Icon: Clock3 },
  { name: 'System', to: '/matrix?tab=system', Icon: Server },
];

/** Which of the four places an address belongs to. Every settings tab but Routines is the system's. */
const placeOf = ({ pathname, search }) => {
  if (pathname === '/domain') return 'House';
  if (pathname === '/matrix') {
    return ['routines', null].includes(new URLSearchParams(search).get('tab')) ? 'Routines' : 'System';
  }
  return ['/profile', '/nexus'].includes(pathname) ? null : 'Home';
};

const Places = ({ withIcons = false }) => {
  const here = placeOf(useLocation());
  return PLACES.map(({ name, to, Icon }) => (
    <Link key={name} to={to} aria-current={name === here ? 'page' : undefined}>
      {withIcons && <Icon aria-hidden="true" size={22} strokeWidth={1.8} />}
      {name}
    </Link>
  ));
};

const AppNav = ({ user = null, overlay = false, onSignIn }) => {
  const { data: users } = useQuery({
    queryKey: ['home', user?.id, 'users'],
    enabled: Boolean(user),
    staleTime: 60 * 1000,
    queryFn: async () => {
      const response = await apiFetch(`${API_BASE_URL}/api/users`);
      if (!response.ok) throw new Error('Failed to fetch users');
      return response.json();
    },
  });
  const name = Array.isArray(users) && users.find((person) => String(person.id) === String(user?.id))?.name;

  return (
    <header className={`app-nav ${overlay ? 'app-nav--overlay' : ''}`}>
      <Link to="/" className="app-nav__name">Alfr3d</Link>
      {user && <nav aria-label="Main" className="app-nav__places"><Places /></nav>}
      {user ? (
        <Link to="/profile" aria-label="Your profile" className="app-nav__you">
          {name ? name.charAt(0).toUpperCase() : <User aria-hidden="true" size={18} />}
        </Link>
      ) : (
        <button type="button" onClick={onSignIn} className="app-nav__sign-in">Sign in</button>
      )}
    </header>
  );
};

AppNav.propTypes = {
  user: PropTypes.object,
  /** On a phone, lie over the top of the page instead of taking room from it. */
  overlay: PropTypes.bool,
  onSignIn: PropTypes.func.isRequired,
};

/** The same four places within a thumb's reach, on phones only. */
export const BottomNav = () => (
  <nav aria-label="Main" className="app-bottom-nav"><Places withIcons /></nav>
);

export default AppNav;

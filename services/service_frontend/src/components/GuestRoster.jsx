import { motion } from 'framer-motion';
import { useState, useEffect, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { User } from 'lucide-react';
import PropTypes from 'prop-types';
import { API_BASE_URL } from '../config';
import { getGravatarUrl } from '../utils/gravatarUtils';
import { formatCreatedDate } from '../utils/timeUtils';
import socket from '../utils/socket';
import { apiFetch } from '../utils/apiClient';

const GuestRoster = ({ initialGuests = null }) => {
  const navigate = useNavigate();
  const [guests, setGuests] = useState([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState(false);
  const hasLoadedInitially = useRef(false);

  const filterGuests = (users) => {
    return users.filter(user => user.type === 'guest' && user.state === 'online');
  };

  const fetchGuests = async () => {
    try {
      setIsLoading(!hasLoadedInitially.current);
      setError(false);
      const response = await apiFetch(`${API_BASE_URL}/api/users?online=true`);
      if (response.ok) {
        const data = await response.json();
        const onlineGuestUsers = filterGuests(data);
        setGuests(onlineGuestUsers);
        if (!hasLoadedInitially.current) {
          hasLoadedInitially.current = true;
        }
      } else {
        if (!hasLoadedInitially.current) {
          setError(true);
        }
      }
    } catch (error) {
      console.error('Failed to fetch online guests:', error);
      if (!hasLoadedInitially.current) {
        setError(true);
      }
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    if (initialGuests && initialGuests.length > 0) {
      setGuests(filterGuests(initialGuests));
      hasLoadedInitially.current = true;
      setIsLoading(false);
    } else {
      fetchGuests();
    }

    const handleUsersUpdate = (users) => {
      const onlineGuestUsers = filterGuests(users);
      setGuests(onlineGuestUsers);
      hasLoadedInitially.current = true;
    };

    socket.on('users', handleUsersUpdate);

    return () => {
      socket.off('users', handleUsersUpdate);
    };
  }, []);

  const formatDate = (dateString) => {
    if (!dateString) return 'UNKNOWN';
    return new Date(dateString).toLocaleDateString();
  };



  // Generate random barcode lines
  const generateBarcode = () => {
    return Array.from({ length: 15 }, (_, i) => ({
      height: Math.random() * 6 + 2, // 2-8px
      width: Math.random() * 2 + 1, // 1-3px
      opacity: Math.random() * 0.5 + 0.3, // 0.3-0.8
      key: i
    }));
  };

  if (isLoading) {
    return (
      <div className="space-y-4">
        <motion.div
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          className="bg-fui-panel border border-fui-border rounded-none p-4 text-center"
        >
          <p className="text-fui-accent font-mono uppercase text-sm">LOADING GUEST DATA...</p>
        </motion.div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="space-y-4">
        <motion.div
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          className="bg-fui-panel border border-fui-border rounded-none p-4 text-center"
        >
          <p className="text-red-400 font-mono uppercase text-sm">GUEST DATA UNAVAILABLE</p>
        </motion.div>
      </div>
    );
  }

  if (guests.length === 0) {
    return (
      <div className="space-y-4">
        <motion.div
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          className="bg-fui-panel border border-fui-border rounded-none p-4 text-center"
        >
          <p className="text-fui-text font-mono uppercase text-sm">NO GUESTS FOUND</p>
        </motion.div>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {guests.map((guest, index) => (
        <motion.div
          key={guest.name || index}
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: index * 0.1, duration: 0.5 }}
           className="relative bg-fui-panel border border-fui-border rounded-none overflow-hidden cursor-pointer"
          onClick={() => navigate(`/domain?tab=personnel&userId=${guest.id}`)}
          >
          {/* Corner Markers */}
          <div className="absolute -top-px -left-px w-3 h-3 border-t-2 border-l-2 border-fui-accent z-10" />
          <div className="absolute -top-px -right-px w-3 h-3 border-t-2 border-r-2 border-fui-accent z-10" />
          <div className="absolute -bottom-px -left-px w-3 h-3 border-b-2 border-l-2 border-fui-accent z-10" />
          <div className="absolute -bottom-px -right-px w-3 h-3 border-b-2 border-r-2 border-fui-accent z-10" />

          {/* Folder Tab */}
          <div className="absolute top-0 left-0 border-r-4 border-fui-accent bg-black/60 px-2 py-1 z-20">
            <h4 className="font-tech text-sm text-white uppercase">GUEST</h4>
          </div>

          {/* Main Content */}
          <div className="flex items-center gap-4 p-4 pt-8">
            {/* Avatar */}
            <div className="flex-shrink-0 w-16 h-16 bg-gray-700 rounded flex items-center justify-center">
              {getGravatarUrl(guest.email) ? (
                <img
                  src={getGravatarUrl(guest.email)}
                  alt={`${guest.name} avatar`}
                  className="w-full h-full rounded object-cover"
                />
              ) : (
                <User size={32} className="text-gray-400 filter grayscale opacity-60" />
              )}
            </div>

             {/* Info */}
             <div className="flex-1 min-w-0 overflow-hidden">
               <h3 className="font-tech text-xl uppercase text-white mb-1">{guest.name}</h3>
                <p className="font-mono text-sm text-fui-text" style={{ maskImage: 'linear-gradient(to right, black 80%, transparent 100%)', WebkitMaskImage: 'linear-gradient(to right, black 80%, transparent 100%)' }}>{guest.email}</p>
             </div>

            {/* Barcode */}
            <div className="flex-shrink-0 w-10 h-20 bg-black/20 flex flex-col items-center justify-center relative">
              <div className="flex flex-col space-y-0.5">
                {generateBarcode().map((line) => (
                  <div
                    key={line.key}
                    className="bg-fui-accent"
                    style={{
                      height: `${line.height}px`,
                      width: `${line.width}px`,
                      opacity: line.opacity
                    }}
                  />
                ))}
              </div>
                <div className="absolute bottom-1 left-1/2 transform -translate-x-1/2 origin-center rotate-[-90deg]">
                  <span className="font-mono text-xs text-fui-text">{formatCreatedDate(guest.created_at)}</span>
                </div>
            </div>
          </div>

           {/* Footer */}
            <div className="bg-fui-accent text-black font-mono text-xs px-4 py-2 text-center">
              LAST ONLINE: {formatDate(guest.last_online)}
            </div>
        </motion.div>
      ))}
    </div>
  );
};

GuestRoster.propTypes = {
  initialGuests: PropTypes.array,
};

export default GuestRoster;

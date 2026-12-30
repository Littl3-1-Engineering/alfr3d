// src/components/Core.jsx

import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import { Moon, Sun } from 'lucide-react';
import { Lottie, LottieSubscription } from 'lottie-react';
import PropTypes from 'prop-types';
import { useState, useEffect, useMemo } from 'react';
import { API_BASE_URL } from '../config';
import HudRing from './HudRing';
import { useSettleOnChange } from '../hooks/useSettleOnChange';
import { getSunAngle, getMoonAngle, getSunAltitude, getMoonAltitude } from '../utils/timeUtils';
import { useTheme } from '../utils/useTheme';
import socket from '../utils/socket';
import { statusTier } from '../utils/containerStatus';
import { apiFetch } from '../utils/apiClient';

// --- A simplified Satellite component ---
const Satellite = ({ radius, angle, size, color, glowColor, opacity = 1, children }) => {
  // Satellite positioning math: Convert polar coordinates (radius, angle) to Cartesian (x, y)
  // Center at 50% (middle of container), scale radius to fit within 0-100% range
  const x = 50 + (radius / 200) * 50 * Math.cos(angle);
  const y = 50 + (radius / 200) * 50 * Math.sin(angle);

  return (
    <div
      className="absolute"
      style={{
        width: size,
        height: size,
        top: `${y}%`,
        left: `${x}%`,
        transform: 'translate(-50%, -50%)',
        backgroundColor: color,
        borderRadius: '50%',
        boxShadow: `0 0 12px ${glowColor}`,
        opacity,
      }}
    >
      {children}
    </div>
  );
};

Satellite.propTypes = {
  radius: PropTypes.number.isRequired,
  angle: PropTypes.number.isRequired,
  size: PropTypes.number.isRequired,
  color: PropTypes.string.isRequired,
  glowColor: PropTypes.string.isRequired,
  opacity: PropTypes.number,
  children: PropTypes.node,
};



// SVG Reticle Component for Technical HUD Display
const SVGReticle = ({ className = "", animate = true, variant = "crosshair" }) => {
  const animationVariants = {
    smooth: { rotate: 360 },
    tactical: {
      rotate: [0, 90, 85, 180, 175, 270, 265, 360],
      transition: {
        duration: 60,
        repeat: Infinity,
        ease: "linear",
        times: [0, 0.125, 0.125, 0.375, 0.375, 0.625, 0.625, 1]
      }
    }
  };

  const renderVariant = () => {
    switch (variant) {
      case "radar":
        return (
          <>
            {/* Concentric Circles */}
            <circle cx="50" cy="50" r="48" fill="none" stroke="currentColor" strokeWidth="0.5" strokeDasharray="5, 5" className="text-fui-accent" />
            <circle cx="50" cy="50" r="35" fill="none" stroke="currentColor" strokeWidth="0.5" className="text-fui-text" />
            <circle cx="50" cy="50" r="20" fill="none" stroke="currentColor" strokeWidth="0.5" className="text-fui-text" />

            {/* Diagonal Lines */}
            <line x1="10" y1="10" x2="90" y2="90" stroke="currentColor" strokeWidth="0.5" className="text-fui-accent" />
            <line x1="90" y1="10" x2="10" y2="90" stroke="currentColor" strokeWidth="0.5" className="text-fui-accent" />

            {/* Radial Spokes */}
            {[0, 45, 90, 135, 180, 225, 270, 315].map((angle, index) => {
              const radian = (angle * Math.PI) / 180;
              const x2 = 50 + 48 * Math.cos(radian);
              const y2 = 50 + 48 * Math.sin(radian);
              return (
                <line
                  key={index}
                  x1="50"
                  y1="50"
                  x2={x2}
                  y2={y2}
                  stroke="currentColor"
                  strokeWidth="0.5"
                  className="text-fui-text"
                />
              );
            })}
          </>
        );
      case "grid":
        return (
          <>
            {/* Grid Pattern */}
            <defs>
              <pattern id="grid" width="10" height="10" patternUnits="userSpaceOnUse">
                <path d="M 10 0 L 0 0 0 10" fill="none" stroke="currentColor" strokeWidth="0.5" className="text-fui-text" />
              </pattern>
            </defs>
            <rect width="100" height="100" fill="url(#grid)" />

            {/* Radial Spokes */}
            {[0, 30, 60, 90, 120, 150, 180, 210, 240, 270, 300, 330].map((angle, index) => {
              const radian = (angle * Math.PI) / 180;
              const x2 = 50 + 48 * Math.cos(radian);
              const y2 = 50 + 48 * Math.sin(radian);
              return (
                <line
                  key={index}
                  x1="50"
                  y1="50"
                  x2={x2}
                  y2={y2}
                  stroke="currentColor"
                  strokeWidth="0.5"
                  className="text-fui-accent"
                />
              );
            })}
          </>
        );
      case "crosshair1":
        return (
          <>
            {/* Inner Solid Arcs */}
            <path
              d="M50 10 A 40 40 0 0 1 90 50"
              fill="none"
              stroke="currentColor"
              strokeWidth="1"
              className="text-fui-text"
            />
            <path
              d="M50 90 A 40 40 0 0 1 10 50"
              fill="none"
              stroke="currentColor"
              strokeWidth="1"
              className="text-fui-text"
            />

            {/* Scale Markers */}
            {[0, 45, 90, 135, 180, 225, 270, 315].map((angle, index) => {
              const radian = (angle * Math.PI) / 180;
              const x1 = 50 + 45 * Math.cos(radian);
              const y1 = 50 + 45 * Math.sin(radian);
              const x2 = 50 + 48 * Math.cos(radian);
              const y2 = 50 + 48 * Math.sin(radian);

              return (
                <line
                  key={index}
                  x1={x1}
                  y1={y1}
                  x2={x2}
                  y2={y2}
                  stroke="currentColor"
                  strokeWidth="0.5"
                  className="text-fui-text"
                />
              );
            })}
          </>
        );
      case "crosshair2":
        return (
          <>
            {/* Outer Dashed Ring */}
            <circle
              cx="50" cy="50" r="48"
              fill="none"
              stroke="currentColor"
              strokeWidth="0.5"
              strokeDasharray="10, 5"
              className="text-fui-text"
            />

            {/* Crosshairs */}
            <line x1="50" y1="5" x2="50" y2="15" stroke="currentColor" strokeWidth="1" className="text-fui-text" />
            <line x1="50" y1="85" x2="50" y2="95" stroke="currentColor" strokeWidth="1" className="text-fui-text" />
            <line x1="5" y1="50" x2="15" y2="50" stroke="currentColor" strokeWidth="1" className="text-fui-text" />
            <line x1="85" y1="50" x2="95" y2="50" stroke="currentColor" strokeWidth="1" className="text-fui-text" />

          </>
        );
      case "crosshair3":
        return (
          <>
            {/* Inner Solid Arcs */}
            <path
              d="M50 10 A 40 40 0 0 1 90 50"
              fill="none"
              stroke="currentColor"
              strokeWidth="1"
              className="text-fui-accent"
            />
            <path
              d="M50 90 A 40 40 0 0 1 10 50"
              fill="none"
              stroke="currentColor"
              strokeWidth="1"
              className="text-fui-accent"
            />

            {/* Crosshairs */}
            <line x1="50" y1="5" x2="50" y2="15" stroke="currentColor" strokeWidth="1" className="text-fui-accent" />
            <line x1="50" y1="85" x2="50" y2="95" stroke="currentColor" strokeWidth="1" className="text-fui-accent" />
            <line x1="5" y1="50" x2="15" y2="50" stroke="currentColor" strokeWidth="1" className="text-fui-accent" />
            <line x1="85" y1="50" x2="95" y2="50" stroke="currentColor" strokeWidth="1" className="text-fui-accent" />

            {/* Scale Markers */}
            {[0, 45, 90, 135, 180, 225, 270, 315].map((angle, index) => {
              const radian = (angle * Math.PI) / 180;
              const x1 = 50 + 45 * Math.cos(radian);
              const y1 = 50 + 45 * Math.sin(radian);
              const x2 = 50 + 48 * Math.cos(radian);
              const y2 = 50 + 48 * Math.sin(radian);

              return (
                <line
                  key={index}
                  x1={x1}
                  y1={y1}
                  x2={x2}
                  y2={y2}
                  stroke="currentColor"
                  strokeWidth="0.5"
                  className="text-fui-accent"
                />
              );
            })}
          </>
        );
      default: // "crosshair"
        return (
          <>
            {/* Outer Dashed Ring */}
            <circle
              cx="50" cy="50" r="48"
              fill="none"
              stroke="currentColor"
              strokeWidth="0.5"
              strokeDasharray="10, 5"
              className="text-fui-accent"
            />

            {/* Inner Solid Arcs */}
            <path
              d="M50 10 A 40 40 0 0 1 90 50"
              fill="none"
              stroke="currentColor"
              strokeWidth="1"
              className="text-fui-text"
            />
            <path
              d="M50 90 A 40 40 0 0 1 10 50"
              fill="none"
              stroke="currentColor"
              strokeWidth="1"
              className="text-fui-text"
            />

            {/* Crosshairs */}
            <line x1="50" y1="5" x2="50" y2="15" stroke="currentColor" strokeWidth="1" className="text-fui-accent" />
            <line x1="50" y1="85" x2="50" y2="95" stroke="currentColor" strokeWidth="1" className="text-fui-accent" />
            <line x1="5" y1="50" x2="15" y2="50" stroke="currentColor" strokeWidth="1" className="text-fui-accent" />
            <line x1="85" y1="50" x2="95" y2="50" stroke="currentColor" strokeWidth="1" className="text-fui-accent" />

            {/* Scale Markers */}
            {[0, 45, 90, 135, 180, 225, 270, 315].map((angle, index) => {
              const radian = (angle * Math.PI) / 180;
              const x1 = 50 + 45 * Math.cos(radian);
              const y1 = 50 + 45 * Math.sin(radian);
              const x2 = 50 + 48 * Math.cos(radian);
              const y2 = 50 + 48 * Math.sin(radian);

              return (
                <line
                  key={index}
                  x1={x1}
                  y1={y1}
                  x2={x2}
                  y2={y2}
                  stroke="currentColor"
                  strokeWidth="0.5"
                  className="text-fui-text"
                />
              );
            })}
          </>
        );
    }
  };

  return (
    <motion.svg
      className={`absolute top-0 left-0 w-full h-full pointer-events-none opacity-40 ${className}`}
      viewBox="0 0 100 100"
      animate={animate ? animationVariants.tactical : {}}
    >
      {renderVariant()}
    </motion.svg>
  );
};

SVGReticle.propTypes = {
  className: PropTypes.string,
  animate: PropTypes.bool,
  variant: PropTypes.oneOf(['crosshair', 'radar', 'crosshair1', 'crosshair2', 'crosshair3', 'grid']),
};

const Core = ({
  initialContainers = null,
  initialDevices = null,
  initialUsers = null,
  onClick = null,
  launchers = [],
}) => {
  const DEFAULT_LOCATION = { latitude: 44.7866, longitude: 20.4489 };

  const [animationData, setAnimationData] = useState(null);
  const [isIntroFinished, setIsIntroFinished] = useState(false);
  const [rotationAngle, setRotationAngle] = useState(0);
  const [containers, setContainers] = useState(initialContainers || []);
  const [users, setUsers] = useState(initialUsers || []);
  const [devices, setDevices] = useState(initialDevices || []);
  const [sunAngle, setSunAngle] = useState(0);
  const [moonAngle, setMoonAngle] = useState(0);
  const [sunAltitude, setSunAltitude] = useState(0);
  const [moonAltitude, setMoonAltitude] = useState(0);
  const [location, setLocation] = useState(null);
  const [health, setHealth] = useState(null);
  const [showTooltip, setShowTooltip] = useState(false);
  const [reticle1Animate, setReticle1Animate] = useState({ rotate: 0, transition: { duration: 4, ease: "easeInOut" } });
  const [reticle2Animate, setReticle2Animate] = useState({ rotate: 0, transition: { duration: 4, ease: "easeInOut" } });
  const [reticle3Animate, setReticle3Animate] = useState({ rotate: 0, transition: { duration: 4, ease: "easeInOut" } });
  const { themeColors } = useTheme();
  const prefersReducedMotion = useReducedMotion();

  // One signature per launcher. A panel opening or closing is a state change like any
  // other, so this hook gives the launcher its settle -- the bounce lands while the panel
  // is sliding in.
  const launcherSignatures = useMemo(() => {
    const signatures = {};
    launchers.forEach((launcher) => { signatures[`launcher-${launcher.id}`] = launcher.isOpen ? 'open' : 'closed'; });
    return signatures;
  }, [launchers]);

  const settling = useSettleOnChange(launcherSignatures);
  const [hoveredLauncher, setHoveredLauncher] = useState(null);

  useEffect(() => {
    fetch('/assets/lottie/logo.json')
      .then(response => response.json())
      .then(data => setAnimationData(data))
      .catch(error => console.error('Error fetching animation data:', error));
  }, []);

  useEffect(() => {
    apiFetch(API_BASE_URL + '/api/environment')
      .then(response => response.ok ? response.json() : null)
      .then(data => {
        if (data && data.latitude != null && data.longitude != null) {
          setLocation({ latitude: data.latitude, longitude: data.longitude });
        }
      })
      .catch(() => {});
  }, []);


  const fetchContainers = async () => {
    try {
      const response = await apiFetch(API_BASE_URL + '/api/containers');
      if (response.ok) {
        const data = await response.json();
        setContainers(data);
      } else {
        console.error('Error fetching containers:', response.status);
        setContainers([{ name: 'test-container', state: 'running', health: 'none', restarts: 0 }]);
      }
    } catch (error) {
      console.error('Error fetching containers:', error);
      setContainers([{ name: 'test-container', state: 'running', health: 'none', restarts: 0 }]);
    }
  };

  const fetchUsers = async () => {
    try {
      const response = await apiFetch(API_BASE_URL + '/api/users?online=true');
      if (response.ok) {
        const data = await response.json();
        setUsers(data);
      } else {
        console.error('Error fetching users:', response.status);
        setUsers([{ name: 'test-user', type: 'user' }]);
      }
    } catch (error) {
      console.error('Error fetching users:', error);
      setUsers([{ name: 'test-user', type: 'user' }]);
    }
  };

  const fetchDevices = async () => {
    try {
      const response = await apiFetch(API_BASE_URL + '/api/devices');
      if (response.ok) {
        const data = await response.json();
        setDevices(data);
      } else {
        console.error('Error fetching devices:', response.status);
        setDevices([{ id: 1, name: 'test-device', type: 'light', user: 'alfr3d', state: 'online' }]);
      }
    } catch (error) {
      console.error('Error fetching devices:', error);
      setDevices([{ id: 1, name: 'test-device', type: 'light', user: 'alfr3d', state: 'online' }]);
    }
  };

  useEffect(() => {
    if (!initialContainers || containers.length === 0) {
      fetchContainers();
    }

    socket.on('containers', setContainers);

    return () => {
      socket.off('containers', setContainers);
    };
  }, []);

  useEffect(() => {
    if (!initialUsers || users.length === 0) {
      fetchUsers();
    }

    const handleUsersUpdate = (users) => {
      setUsers(users.filter(user => user.state === 'online'));
    };

    socket.on('users', handleUsersUpdate);

    return () => {
      socket.off('users', handleUsersUpdate);
    };
  }, []);

  useEffect(() => {
    if (!initialDevices || devices.length === 0) {
      fetchDevices();
    }

    socket.on('devices', setDevices);

    return () => {
      socket.off('devices', setDevices);
    };
  }, []);

  // Animation logic: Tactical "thinking" rotation after intro finishes
  // Generates stuttering rotation angles with tactical scanning patterns
  useEffect(() => {
    if (isIntroFinished) {
      let timeoutId;
      const triggerTacticalRotation = () => {
        // Create tactical scanning patterns
        const patterns = [
          (Math.random() - 0.5) * 30,  // Small adjustment
          (Math.random() - 0.5) * 45,  // Medium scan
          (Math.random() - 0.5) * 20,  // Fine adjustment
        ];
        const newAngle = patterns[Math.floor(Math.random() * patterns.length)];
        setRotationAngle(newAngle);
        const tacticalDelay = Math.random() * 3000 + 500; // Faster, more erratic timing
        timeoutId = setTimeout(triggerTacticalRotation, tacticalDelay);
      };
      triggerTacticalRotation();
      return () => clearTimeout(timeoutId);
    }
  }, [isIntroFinished]);

  const refreshHealth = () => {
    apiFetch(API_BASE_URL + '/api/health')
      .then(response => response.ok ? response.json() : null)
      .then(data => data && setHealth(data))
      .catch(() => {});
  };

  useEffect(() => {
    refreshHealth();
  }, []);

  // Effect to update sun/moon/clock angles based on real ephemeris (lat/lon + time)
  useEffect(() => {
    const loc = location || DEFAULT_LOCATION;
    const updateAstroAngles = () => {
      const now = new Date();
      setSunAltitude(getSunAltitude(now, loc.latitude, loc.longitude));
      setMoonAltitude(getMoonAltitude(now, loc.latitude, loc.longitude));
      setSunAngle(getSunAngle(now, loc.latitude, loc.longitude));
      setMoonAngle(getMoonAngle(now, loc.latitude, loc.longitude));
    };
    updateAstroAngles();
    const interval = setInterval(updateAstroAngles, 60000); // Update every minute
    return () => clearInterval(interval);
  }, [location]);

  const formatUptime = (seconds) => {
    if (seconds == null) return 'N/A';
    const d = Math.floor(seconds / 86400);
    const h = Math.floor((seconds % 86400) / 3600);
    const m = Math.floor((seconds % 3600) / 60);
    return `${d}d ${h}h ${m}m`;
  };

  // Effect for reticle 1 independent rotation
  useEffect(() => {
    let timeoutId;
    const updateReticle1 = () => {
      const newAngle = (Math.random() - 0.5) * 180; // -90 to 90
      const duration = Math.random() * 2 + 3; // 3 to 5 seconds
      setReticle1Animate({ rotate: newAngle, transition: { duration, ease: "easeInOut" } });
      timeoutId = setTimeout(updateReticle1, duration * 1000);
    };
    updateReticle1();
    return () => clearTimeout(timeoutId);
  }, []);

  // Effect for reticle 2 independent rotation
  useEffect(() => {
    let timeoutId;
    const updateReticle2 = () => {
      const newAngle = (Math.random() - 0.5) * 180; // -90 to 90
      const duration = Math.random() * 2 + 3; // 3 to 5 seconds
      setReticle2Animate({ rotate: newAngle, transition: { duration, ease: "easeInOut" } });
      timeoutId = setTimeout(updateReticle2, duration * 1000);
    };
    updateReticle2();
    return () => clearTimeout(timeoutId);
  }, []);

  // Effect for reticle 3 independent rotation
  useEffect(() => {
    let timeoutId;
    const updateReticle3 = () => {
      const newAngle = (Math.random() - 0.5) * 180; // -90 to 90
      const duration = Math.random() * 2 + 3; // 3 to 5 seconds
      setReticle3Animate({ rotate: newAngle, transition: { duration, ease: "easeInOut" } });
      timeoutId = setTimeout(updateReticle3, duration * 1000);
    };
    updateReticle3();
    return () => clearTimeout(timeoutId);
  }, []);

  return (
    // Responsive container that maintains a square aspect ratio
    <div
      className={`relative w-full max-w-[450px] aspect-square ${onClick ? 'cursor-pointer' : ''}`}
      onMouseEnter={() => { setShowTooltip(true); refreshHealth(); }}
      onMouseLeave={() => setShowTooltip(false)}
      onClick={onClick || undefined}
      role={onClick ? 'button' : undefined}
      tabIndex={onClick ? 0 : undefined}
    >
      <AnimatePresence>
        {showTooltip && (
          <motion.div
            initial={{ opacity: 0, y: -8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -8 }}
            transition={{ duration: 0.2 }}
            className="absolute top-2 left-1/2 -translate-x-1/2 z-30 px-3 py-2 font-mono text-[10px] text-primary border border-primary/40 bg-black/80 rounded pointer-events-none whitespace-nowrap"
          >
            <div>SYSTEM UPTIME: {formatUptime(health && health.uptime_seconds)}</div>
            <div>VERSION: {health ? health.version : '...'}</div>
            {onClick && <div className="text-fui-accent mt-1">◈ TAP FOR QUICK CONTROLS</div>}
          </motion.div>
        )}
      </AnimatePresence>

      <motion.div
        className="absolute inset-0"
        animate={{ rotate: rotationAngle, scale: 0.35 }}
        transition={{ duration: 0.7, ease: "easeInOut" }}
        style={{ originX: '50%', originY: '50%', zIndex: 1 }}
      >
        {animationData && (
          <Lottie
            src={animationData}
            loop={false}
            autoplay={true}
            subscriptions={{ [LottieSubscription.complete]: () => setIsIntroFinished(true) }}
            rendererSettings={{ runExpressions: false }}
          />
        )}
      </motion.div>



      {/* SVG Technical Reticles */}
      <motion.div animate={reticle1Animate} className="absolute inset-0">
        <SVGReticle animate={false} variant="crosshair3" />
      </motion.div>
      <motion.div animate={reticle2Animate} className="absolute inset-0">
        <SVGReticle className="scale-75 opacity-30" animate={false} variant="crosshair2" />
      </motion.div>
      <motion.div animate={reticle3Animate} className="absolute inset-0">
        <SVGReticle className="scale-50 opacity-20" animate={false} variant="crosshair1" />
      </motion.div>

      {/* User Orbit - Outer ring */}
      {/* Orbit calculations: Tactical stuttering rotation over 30 seconds */}
      <motion.div
        className="absolute top-0 left-0 w-full h-full"
        animate={prefersReducedMotion ? { rotate: 0 } : {
          rotate: 360,
          transition: {
            duration: 30,
            repeat: Infinity,
            ease: "linear"
          }
        }}
        style={{ zIndex: 10 }}
      >
        {users.map((user, index) => (
          <Satellite
            key={`user-${user.name}`}
            radius={160} // 80% ring radius
            angle={(index / users.length) * 2 * Math.PI}
            size={10}
            color={user.type === 'guest' ? themeColors.warning : themeColors.success}
            glowColor={user.type === 'guest' ? themeColors.warning : themeColors.success}
          />
        ))}
      </motion.div>

      {/* Alfr3d Devices Orbit - Middle ring */}
      {/* Orbit calculations: Tactical scanning rotation with stuttering */}
      <motion.div
        className="absolute top-0 left-0 w-full h-full"
        animate={prefersReducedMotion ? { rotate: 0 } : {
          rotate: -360,
          transition: {
            duration: 60,
            repeat: Infinity,
            ease: "linear"
          }
        }}
        style={{ zIndex: 10 }}
      >
        {devices.filter(device => device.user === 'alfr3d').map((device, index) => {
          const deviceColor = device.state === 'online' ? themeColors.success : themeColors.warning;
          return (
            <Satellite
              key={`device-${device.id}`}
              radius={120} // 60% ring radius
              angle={(index / devices.filter(d => d.user === 'alfr3d').length) * 2 * Math.PI}
              size={8}
              color={deviceColor}
              glowColor={deviceColor}
            />
          );
        })}
      </motion.div>

      {/* Container Orbit - This div rotates on top of everything */}
      {/* Orbit calculations: Tactical counter-clockwise rotation with scanning patterns */}
      <motion.div
        className="absolute top-0 left-0 w-full h-full"
        animate={prefersReducedMotion ? { rotate: 0 } : {
          rotate: 360,
          transition: {
            duration: 60,
            repeat: Infinity,
            ease: "linear"
          }
        }}
        style={{ zIndex: 10 }}
      >
        {containers.map((container, index) => {
          // Severity comes from Docker's own state/healthcheck verdict, not from how
          // much CPU the container happens to be using at this instant.
          let color, glowColor, size;
          const tier = statusTier(container);
          if (tier === 'ok') {
            color = themeColors.success; // Green for healthy
            glowColor = themeColors.success;
            size = 8;
          } else if (tier === 'warn') {
            color = themeColors.warning; // Yellow for starting/degraded
            glowColor = themeColors.warning;
            size = 10;
          } else {
            color = themeColors.error; // Red for unhealthy/down
            glowColor = themeColors.error;
            size = 12;
          }
          return (
            <Satellite
              key={`container-${container.name}`}
              radius={80} // 40% ring radius
              angle={(index / containers.length) * 2 * Math.PI}
              size={size}
              color={color}
              glowColor={glowColor}
            />
          );
        })}
      </motion.div>

      {/* Launcher ring - the only orbit that does NOT turn.
          These are controls, not readouts: a target that drifts is a target you have to
          chase, and an open panel's node doubles as the "what is open" indicator, which
          only works if it stays where you left it. */}
      <div className="absolute top-0 left-0 w-full h-full" style={{ zIndex: 20 }}>
        {launchers.map((launcher, index) => {
          const key = `launcher-${launcher.id}`;
          const isSettling = settling.has(key);
          const hovered = hoveredLauncher === launcher.id;
          // Opening flares magenta through the bounce so the colour lands before the
          // corner brackets snap on, rather than the two arriving at once.
          const state = isSettling
            ? 'resolve'
            : launcher.isOpen
              ? 'active'
              : hovered
                ? 'working'
                : 'idle';
          const tone = isSettling && launcher.isOpen ? 'magenta' : null;
          return (
            <Satellite
              key={key}
              radius={200}
              angle={(index / launchers.length) * 2 * Math.PI - Math.PI / 2}
              size={30}
              color="transparent"
              glowColor="transparent"
            >
              <span
                className="block"
                onMouseEnter={() => setHoveredLauncher(launcher.id)}
                onMouseLeave={() => setHoveredLauncher(null)}
                onFocus={() => setHoveredLauncher(launcher.id)}
                onBlur={() => setHoveredLauncher(null)}
              >
                <HudRing
                  shape={launcher.shape}
                  state={state}
                  tone={tone}
                  size={30}
                  // The whole Core box is itself a "tap for Quick Controls" button (see
                  // `onClick` on the wrapper below), and these launcher buttons live inside
                  // it. Without stopping propagation, every launcher click bubbled up and
                  // fired that handler too, so opening Weather (or any other panel) also
                  // opened Quick Controls behind it.
                  onClick={(event) => {
                    event.stopPropagation();
                    launcher.onToggle();
                  }}
                  pressed={!!launcher.isOpen}
                  label={`${launcher.isOpen ? 'Close' : 'Open'} ${launcher.label}`}
                />
              </span>
            </Satellite>
          );
        })}
      </div>

      {/* Sun Orbit - Positioned by solar ephemeris (lat/lon + time), dimmed below horizon */}
      <div className="absolute top-0 left-0 w-full h-full" style={{ zIndex: 10 }}>
        <Satellite
          radius={240} // Outside the rings
          angle={sunAngle}
          size={24}
          color="transparent"
          glowColor={themeColors.warning}
          opacity={sunAltitude >= 0 ? 1 : 0.3}
        >
          <Sun className="w-full h-full" style={{ color: themeColors.warning }} />
        </Satellite>
      </div>

      {/* Moon Orbit - Positioned by lunar ephemeris (lat/lon + time), dimmed below horizon */}
      <div className="absolute top-0 left-0 w-full h-full" style={{ zIndex: 10 }}>
        <Satellite
          radius={220} // Just inside the sun orbit
          angle={moonAngle}
          size={18}
          color="transparent"
          glowColor={themeColors.accent}
          opacity={moonAltitude >= 0 ? 1 : 0.3}
        >
          <Moon className="w-full h-full" style={{ color: themeColors.accent }} />
        </Satellite>
      </div>
    </div>
  );
};

Core.propTypes = {
  initialContainers: PropTypes.array,
  initialDevices: PropTypes.array,
  initialUsers: PropTypes.array,
  onClick: PropTypes.func,
  launchers: PropTypes.arrayOf(PropTypes.shape({
    id: PropTypes.string.isRequired,
    label: PropTypes.string.isRequired,
    shape: PropTypes.string.isRequired,
    isOpen: PropTypes.bool,
    onToggle: PropTypes.func.isRequired,
  })),
};

export default Core;

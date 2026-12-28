import { useState, useEffect } from 'react';
import PropTypes from 'prop-types';
import { MapContainer, TileLayer, Marker, Circle } from 'react-leaflet';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import { API_BASE_URL } from '../config';
import socket from '../utils/socket';
import { useTheme } from '../utils/useTheme';
import { apiFetch } from '../utils/apiClient';

const LocationPanel = ({ setTitle, initialLocation = null }) => {
  const { themeColors } = useTheme();
  const [envData, setEnvData] = useState(initialLocation || {});
  const [isLoading, setIsLoading] = useState(!initialLocation);
  const [error, setError] = useState(false);
  const coordKey = envData.latitude && envData.longitude ? `${envData.latitude}-${envData.longitude}` : 'no-location';

  // Custom crosshair icon
  const crosshairIcon = new L.DivIcon({
    html: `
      <div style="
        width: 20px;
        height: 20px;
        border: 2px solid ${themeColors.env};
        border-radius: 50%;
        position: relative;
      ">
        <div style="
          position: absolute;
          top: 50%;
          left: 0;
          right: 0;
          height: 2px;
          background: ${themeColors.env};
          transform: translateY(-50%);
        "></div>
        <div style="
          position: absolute;
          left: 50%;
          top: 0;
          bottom: 0;
          width: 2px;
          background: ${themeColors.env};
          transform: translateX(-50%);
        "></div>
      </div>
    `,
    className: 'custom-crosshair',
    iconSize: [20, 20],
    iconAnchor: [10, 10]
  });

  const fetchEnv = async () => {
    try {
      setError(false);
      const response = await apiFetch(`${API_BASE_URL}/api/environment`);
      if (response.ok) {
        const data = await response.json();
        setEnvData(data);
      } else {
        setError(true);
      }
    } catch (error) {
      console.error('Failed to fetch environment:', error);
      setError(true);
    }
  };

  useEffect(() => {
    if (!initialLocation || !envData.city) {
      fetchEnv().finally(() => setIsLoading(false));
    }
    const handleEnvUpdate = (data) => {
      setEnvData(data);
      setIsLoading(false);
    };

    socket.on('environment', handleEnvUpdate);

    return () => {
      socket.off('environment', handleEnvUpdate);
    };
  }, []);

  useEffect(() => {
    if (setTitle && envData.city) {
      const cityAbbrev = abbreviateCity(envData.city);
      setTitle(`LOCATION ${cityAbbrev}-42`);
    }
  }, [envData.city, setTitle]);

  const abbreviateCity = (city) => {
    if (!city) return 'UNK';
    const words = city.split(' ');
    if (words.length > 1) {
      return words.map(w => w[0]).join('').toUpperCase();
    } else {
      return (city[0] + city[city.length - 1]).toUpperCase();
    }
  };

  const formatCoord = (coord) => {
    if (coord == null) return 'N/A';
    const abs = Math.abs(coord);
    const degrees = Math.floor(abs);
    const minutes = Math.floor((abs % 1) * 60);
    const seconds = Math.round(((abs % 1) * 60 % 1) * 60);
    return degrees + '°' + minutes + "'" + seconds + '"';
  };

  const latFormatted = formatCoord(envData.latitude);
  const longFormatted = formatCoord(envData.longitude);

  // Check if we have valid coordinates
  const hasValidCoords = envData.latitude != null && envData.longitude != null && !error;

  return (
    <div className="p-4 relative">
      {/* Map Area */}
        {isLoading ? (
          <div className="min-h-[240px] bg-tech-grid bg-[length:20px_20px] relative flex items-center justify-center">
            <p className="text-fui-accent font-mono uppercase text-sm">LOCATING...</p>
          </div>
        ) : hasValidCoords ? (
          <MapContainer
            key={coordKey}
            center={[envData.latitude, envData.longitude]}
            zoom={15}
            maxZoom={16}
            minZoom={14}
            style={{ height: 'auto', minHeight: '240px', width: '100%' }}
            className="rounded-none"
            zoomControl={false}
          >
            <TileLayer
              url="https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}"
              maxNativeZoom={16}
              attribution='Tiles &copy; Esri &mdash; Esri, DeLorme, NAVTEQ'
            />
            <Marker position={[envData.latitude, envData.longitude]} icon={crosshairIcon} />
            <Circle
              center={[envData.latitude, envData.longitude]}
              radius={100}
              pathOptions={{
                color: themeColors.env,
                fillColor: themeColors.env,
                fillOpacity: 0.1,
                weight: 2
              }}
            />
          </MapContainer>
        ) : (
          <div className="min-h-[240px] bg-tech-grid bg-[length:20px_20px] relative flex items-center justify-center">
            <p className="text-red-400 font-mono uppercase text-sm">LOCATION UNAVAILABLE</p>
          </div>
        )}

        {/* Footer Data */}
        <div className="flex gap-4 mt-4">
          <div className="flex flex-col">
            <p className="text-xs text-fui-text/60 font-mono uppercase">PNT TRACK #1</p>
            <p className="text-lg font-mono text-fui-text">{latFormatted}</p>
          </div>
          <div className="flex flex-col">
            <p className="text-xs text-fui-text/60 font-mono uppercase">PNT TRACK #2</p>
            <p className="text-lg font-mono text-fui-text">{longFormatted}</p>
          </div>
        </div>
    </div>
  );
};

LocationPanel.propTypes = {
  setTitle: PropTypes.func,
  initialLocation: PropTypes.object,
};

export default LocationPanel;

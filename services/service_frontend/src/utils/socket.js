import { WS_BASE_URL } from '../config';
import * as authStore from './authStore';
import { isSharedScreen } from './sharedScreen';

// A browser can't set headers on a WebSocket, so the token travels as a second subprotocol. The
// backend (service_api/auth/read_gate.py) echoes back only this marker.
const BEARER_PROTOCOL = 'alfr3d.bearer';

const DEV = import.meta.env.DEV;

const logger = {
  log: (...args) => { if (DEV) console.log(...args); },
  warn: (...args) => { if (DEV) console.warn(...args); },
  error: (...args) => { console.error(...args); },
};

class SocketClient {
  constructor() {
    this.socket = null;
    this.listeners = new Map();
    this.reconnectAttempts = 0;
    this.maxReconnectAttempts = 5;
    this.reconnectDelay = 1000;
    this.isConnected = false;
    this.wanted = false;
    this.reconnectTimer = null;
    this.signedIn = false;
    authStore.subscribe(() => this.onAuthChange());
  }

  /** Signing in opens a socket the anonymous attempts couldn't; signing out drops it. */
  onAuthChange() {
    const signedIn = authStore.getAccessToken() !== null;
    if (signedIn === this.signedIn) return;
    this.signedIn = signedIn;
    if (!this.wanted) return;
    this.reconnectAttempts = 0;
    if (signedIn) this.connect();
    else this.socket?.close();
  }

  connect() {
    this.wanted = true;
    clearTimeout(this.reconnectTimer);
    const wsUrl = WS_BASE_URL.replace(/^http/, 'ws') + '/ws' + (isSharedScreen() ? '?screen=shared' : '');
    logger.log('Connecting to WebSocket:', wsUrl);
    if (this.socket && this.socket.readyState === WebSocket.OPEN) {
      logger.log('WebSocket already connected');
      return;
    }
    const token = authStore.getAccessToken();
    const ws = token ? new WebSocket(wsUrl, [BEARER_PROTOCOL, token]) : new WebSocket(wsUrl);
    this.socket = ws;

    this.socket.onopen = () => {
      logger.log('WebSocket connected');
      this.isConnected = true;
      this.reconnectAttempts = 0;
    };

    this.socket.onclose = () => {
      // Replaced by a newer socket (signed in while an anonymous attempt was still pending).
      if (this.socket && this.socket !== ws) return;
      logger.log('WebSocket disconnected');
      this.isConnected = false;
      this.attemptReconnect();
    };

    this.socket.onerror = (error) => {
      logger.error('WebSocket error:', error);
    };

    this.socket.onmessage = (event) => {
      try {
        const message = JSON.parse(event.data);
        if (message.event && this.listeners.has(message.event)) {
          this.listeners.get(message.event).forEach(callback => callback(message.data));
        }
      } catch (e) {
        logger.error('Error parsing WebSocket message:', e);
      }
    };
  }

  attemptReconnect() {
    if (this.wanted && this.reconnectAttempts < this.maxReconnectAttempts) {
      this.reconnectAttempts++;
      logger.log(`Attempting to reconnect (${this.reconnectAttempts}/${this.maxReconnectAttempts})...`);
      this.reconnectTimer = setTimeout(() => this.connect(), this.reconnectDelay);
    }
  }

  on(event, callback) {
    if (!this.listeners.has(event)) {
      this.listeners.set(event, new Set());
    }
    this.listeners.get(event).add(callback);
    return () => this.off(event, callback);
  }

  off(event, callback) {
    if (this.listeners.has(event)) {
      this.listeners.get(event).delete(callback);
    }
  }

  emit(event, data) {
    if (this.socket && this.socket.readyState === WebSocket.OPEN) {
      this.socket.send(JSON.stringify({ event, data }));
    }
  }

  close() {
    this.wanted = false;
    clearTimeout(this.reconnectTimer);
    if (this.socket) {
      this.socket.close();
      this.socket = null;
      this.isConnected = false;
    }
  }
}

export const socket = new SocketClient();
export default socket;

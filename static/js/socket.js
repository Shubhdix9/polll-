/**
 * socket.js — Room 76 WebSocket client (Disabled for Localtunnel)
 * We now rely entirely on the robust AJAX polling fallback in recorder.js
 * to avoid DOMExceptions and proxy disconnects on free tunnels.
 */

(function() {
  'use strict';

  // Dummy socket object so recorder.js doesn't throw ReferenceErrors
  const Room76Socket = {
    on(event, fn) {
      // Do nothing, we are using AJAX polling fallback
    },
    send(data) {
      // Do nothing
    },
    disconnect() {
      // Do nothing
    },
    get isConnected() {
      return false;
    },
  };

  // Expose globally
  window.Room76Socket = Room76Socket;

})();

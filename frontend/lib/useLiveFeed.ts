"use client";

import { useEffect, useRef, useState } from "react";
import { getToken } from "./api";

const CONFIGURED_WS_URL = process.env.NEXT_PUBLIC_WS_URL;
const WS_URL = (() => {
  if (typeof window === "undefined") return CONFIGURED_WS_URL ?? "ws://localhost:8000/ws";
  const configured = CONFIGURED_WS_URL ?? "";
  if (!configured || /\/\/(localhost|127\.0\.0\.1)(:|\/|$)/.test(configured)) {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    return `${protocol}//${window.location.host}/ws`;
  }
  return configured;
})();

export interface LiveMessage {
  topic: string;
  data: Record<string, unknown>;
}

type Handler = (message: LiveMessage) => void;

/**
 * Websocket feed with exponential reconnect.
 *
 * The backend sends a `desync` frame when a console has fallen too far behind
 * to catch up from the stream. That's the signal to refetch from REST rather
 * than keep patching local state — otherwise the console silently drifts out
 * of agreement with the server about which alarms are open.
 */
export function useLiveFeed(onMessage: Handler) {
  const [connected, setConnected] = useState(false);
  const handlerRef = useRef(onMessage);
  handlerRef.current = onMessage;

  useEffect(() => {
    let socket: WebSocket | null = null;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    let delay = 1000;
    let closed = false;

    const connect = () => {
      const token = getToken();
      if (!token || closed) return;

      socket = new WebSocket(`${WS_URL}?token=${encodeURIComponent(token)}`);

      socket.onopen = () => {
        setConnected(true);
        delay = 1000;
      };

      socket.onmessage = (event) => {
        try {
          const message = JSON.parse(event.data) as LiveMessage;
          if (message.topic === "ping") return;
          handlerRef.current(message);
        } catch {
          /* ignore malformed frame */
        }
      };

      socket.onclose = () => {
        setConnected(false);
        if (closed) return;
        retryTimer = setTimeout(connect, delay);
        delay = Math.min(delay * 2, 30000);
      };

      socket.onerror = () => socket?.close();
    };

    connect();

    return () => {
      closed = true;
      if (retryTimer) clearTimeout(retryTimer);
      socket?.close();
    };
  }, []);

  return connected;
}

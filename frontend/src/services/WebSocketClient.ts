import { MapPreset, RoomStatePacket, RoomSummary, ServerPacket, ShrinkPace } from "../types/protocol";

export interface CreateRoomPayload {
  name: string;
  bpm: number;
  cutoff_ms: number;
  max_players: number;
  map_preset?: MapPreset;
  shrink_pace?: ShrinkPace;
}

export async function fetchRooms(): Promise<RoomSummary[]> {
  const res = await fetch("/api/rooms");
  if (!res.ok) {
    throw new Error(`Failed to fetch rooms (${res.status})`);
  }
  const data = (await res.json()) as { rooms: RoomSummary[] };
  return data.rooms;
}

export async function createRoom(payload: CreateRoomPayload): Promise<RoomStatePacket> {
  const res = await fetch("/api/rooms", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw new Error(`Failed to create room (${res.status})`);
  }
  return (await res.json()) as RoomStatePacket;
}

export type PacketHandler = (packet: ServerPacket) => void;
export type StatusHandler = (connected: boolean, reason?: string) => void;

export class GameWebSocketClient {
  private ws: WebSocket | null = null;
  private onPacket: PacketHandler;
  private onStatus: StatusHandler;

  constructor(onPacket: PacketHandler, onStatus: StatusHandler) {
    this.onPacket = onPacket;
    this.onStatus = onStatus;
  }

  connect(roomId: string, playerName: string): void {
    this.disconnect();
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${window.location.host}/ws/${encodeURIComponent(
      roomId
    )}?name=${encodeURIComponent(playerName)}`;

    const ws = new WebSocket(url);
    this.ws = ws;

    ws.onopen = () => {
      if (this.ws === ws) {
        this.onStatus(true);
      }
    };

    ws.onmessage = (event) => {
      try {
        const packet = JSON.parse(event.data) as ServerPacket;
        this.onPacket(packet);
      } catch (err) {
        console.error("Failed to parse WS message:", err);
      }
    };

    ws.onclose = (event) => {
      if (this.ws === ws) {
        this.ws = null;
        this.onStatus(false, event.reason || "Disconnected");
      }
    };

    ws.onerror = () => {
      // onclose handles cleanup
    };
  }

  send(payload: Record<string, unknown>): void {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(payload));
    }
  }

  disconnect(): void {
    if (this.ws) {
      const ws = this.ws;
      this.ws = null;
      ws.close();
    }
  }
}

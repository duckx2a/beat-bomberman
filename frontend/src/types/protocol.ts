export type MoveDir = "U" | "D" | "L" | "R" | "S";
export type BotDifficulty = "easy" | "normal" | "hard" | "master";
export type MapPreset = "classic" | "labyrinth" | "fortress";
export type ShrinkPace = "fast" | "standard" | "arena";

export interface ValidActions {
  U: boolean;
  D: boolean;
  L: boolean;
  R: boolean;
  S: boolean;
  BOMB: boolean;
}

export type DangerLevel = "safe" | "caution" | "lethal";

export interface DangerActionInfo {
  level: DangerLevel;
  rem: number | null;
  in_active_flame: boolean;
}

export interface DangerActions {
  U: DangerActionInfo;
  D: DangerActionInfo;
  L: DangerActionInfo;
  R: DangerActionInfo;
  S: DangerActionInfo;
}

export interface RoomParticipant {
  slot_id: string;
  name: string;
  is_bot: boolean;
  ready: boolean;
  bot_difficulty?: BotDifficulty | null;
  player_id: number | null;
}

export interface RoomSummary {
  room_id: string;
  name: string;
  phase: "waiting" | "playing" | "finished";
  bpm: number;
  cutoff_ms: number;
  max_players: number;
  map_preset?: MapPreset;
  shrink_pace?: ShrinkPace;
  player_count: number;
  human_count: number;
}

export interface RoomStatePacket {
  type: "ROOM_STATE";
  room_id: string;
  name: string;
  phase: "waiting" | "playing" | "finished";
  bpm: number;
  cutoff_ms: number;
  max_players: number;
  map_preset?: MapPreset;
  shrink_pace?: ShrinkPace;
  participants: RoomParticipant[];
}

export interface WelcomePacket {
  type: "WELCOME";
  slot_id: string;
  room_id: string;
  name: string;
}

export interface InitPacket {
  type: "INIT";
  player_id: number;
  bpm: number;
  cutoff_ms: number;
  board_size: number;
  max_turns: number;
  bomb_fuse: number;
  bomb_range: number;
  bomb_capacity: number;
  first_shrink_turn: number;
  shrink_interval: number;
}

export interface CountdownPacket {
  type: "COUNTDOWN";
  count: number;
  bpm: number;
  board: string[];
  players: BeatPlayer[];
}

export interface BeatPlayer {
  id: number;
  name: string;
  is_bot: boolean;
  bot_difficulty?: BotDifficulty | null;
  x: number;
  y: number;
  alive: boolean;
  score: number;
}

export interface BeatBomb {
  owner: number;
  x: number;
  y: number;
  explode_at: number;
  effective_explode_at?: number;
  effective_rem?: number;
  chained?: boolean;
}

export interface BlastCell {
  x: number;
  y: number;
  min_rem: number;
}

export interface GridPoint {
  x: number;
  y: number;
}

export interface BeatFlame {
  x: number;
  y: number;
  last_lethal_turn: number;
}

export interface BeatStatePacket {
  type: "BEAT_STATE";
  turn: number;
  server_timestamp: number;
  board: string[];
  players: BeatPlayer[];
  bombs: BeatBomb[];
  blast_cells?: BlastCell[];
  flames: BeatFlame[];
  valid_actions: ValidActions;
  danger_actions?: DangerActions;
  bomb_preview_cells?: GridPoint[];
}

export interface ActionCmdPacket {
  type: "ACTION_CMD";
  turn: number;
  move: MoveDir;
  bomb: 0 | 1;
}

export interface PlayerRanking {
  rank: number;
  player_id: number;
  name: string;
  is_bot: boolean;
  bot_difficulty?: BotDifficulty | null;
  alive: boolean;
  death_turn: number | null;
  death_cause: string | null;
  survival_score: number;
  kill_share: number;
  total_score: number;
}

export interface GameOverPacket {
  type: "GAME_OVER";
  room_id: string;
  turn: number;
  rankings: PlayerRanking[];
}

export interface ErrorPacket {
  type: "ERROR";
  message: string;
}

export type ServerPacket =
  | WelcomePacket
  | RoomStatePacket
  | InitPacket
  | CountdownPacket
  | BeatStatePacket
  | GameOverPacket
  | ErrorPacket;

export interface QueuedIntent {
  move: MoveDir;
  bomb: 0 | 1;
  locked: boolean;
}

export interface NextBeatBuffer {
  move: MoveDir | null;
  bomb: 0 | 1;
}

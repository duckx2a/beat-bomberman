import type { MoveDir, ValidActions } from "../types/protocol";

export const OPPOSITE_DIR: Record<Exclude<MoveDir, "S">, MoveDir> = {
  U: "D",
  D: "U",
  L: "R",
  R: "L",
};

export interface MoveResolution {
  move: MoveDir;
  cancelledToStay: boolean;
  accepted: boolean;
}

/**
 * Resolve a directional key press against the currently queued Ghost Preview move.
 *
 * Pressing the opposite direction of the active Ghost (e.g. pressing D while Ghost is U)
 * pulls the Ghost back onto the player's current cell ("S") even if the opposite tile is
 * blocked by a wall/crate/bomb, preventing eaten cancel keys and accidental jumps into hazards.
 */
export function resolveMoveInput(
  currentMove: MoveDir,
  requestedDir: MoveDir,
  validActions: ValidActions
): MoveResolution {
  if (requestedDir === "S") {
    return { move: "S", cancelledToStay: currentMove !== "S", accepted: true };
  }

  if (currentMove !== "S" && OPPOSITE_DIR[currentMove] === requestedDir) {
    return { move: "S", cancelledToStay: true, accepted: true };
  }

  if (!validActions[requestedDir]) {
    return { move: currentMove, cancelledToStay: false, accepted: false };
  }

  return { move: requestedDir, cancelledToStay: false, accepted: true };
}

export function resolveBufferedMoveInput(
  currentBuffered: MoveDir | null,
  requestedDir: MoveDir
): { move: MoveDir; cancelledToStay: boolean } {
  if (requestedDir === "S") {
    return { move: "S", cancelledToStay: currentBuffered !== null && currentBuffered !== "S" };
  }

  if (currentBuffered && currentBuffered !== "S" && OPPOSITE_DIR[currentBuffered] === requestedDir) {
    return { move: "S", cancelledToStay: true };
  }

  return { move: requestedDir, cancelledToStay: false };
}

export function canAcceptMoveClick(
  currentMove: MoveDir,
  dir: MoveDir,
  validActions: ValidActions
): boolean {
  if (dir === "S") return validActions.S;
  if (currentMove !== "S" && OPPOSITE_DIR[currentMove] === dir) return true;
  return validActions[dir];
}

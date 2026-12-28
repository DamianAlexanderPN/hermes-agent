import type { SessionInfo } from "@/lib/api";

export type SessionRunState = "running" | "paused" | "idle";

export type SidebarSession = SessionInfo & {
  cluster_key?: string | null;
  cluster_title?: string | null;
  run_state?: SessionRunState | null;
};

export type SessionListEntry =
  | { kind: "session"; session: SidebarSession }
  | {
      kind: "cluster";
      key: string;
      title: string;
      sessions: SidebarSession[];
      lastActive: number;
      profiles: string[];
      runState: SessionRunState;
    };

/** Group consecutive-or-scattered rows that share a backend ``cluster_key``.
 *  A key with only one row stays a standalone session. Cluster position is
 *  the first (most recent) member in the already-sorted list. */
export function groupSessionsForSidebar(sessions: SidebarSession[]): SessionListEntry[] {
  const counts = new Map<string, number>();
  for (const session of sessions) {
    const key = session.cluster_key?.trim();
    if (!key) continue;
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }

  const emitted = new Set<string>();
  const entries: SessionListEntry[] = [];
  for (const session of sessions) {
    const key = session.cluster_key?.trim();
    if (!key || (counts.get(key) ?? 0) < 2) {
      entries.push({ kind: "session", session });
      continue;
    }
    if (emitted.has(key)) continue;
    emitted.add(key);
    const members = sessions.filter((row) => row.cluster_key?.trim() === key);
    const profiles = [
      ...new Set(members.map((row) => row.profile).filter((name): name is string => !!name)),
    ];
    const runState: SessionRunState = members.some((row) => row.run_state === "running")
      ? "running"
      : members.some((row) => row.run_state === "paused")
        ? "paused"
        : "idle";
    entries.push({
      kind: "cluster",
      key,
      title: session.cluster_title?.trim() || key,
      sessions: members,
      lastActive: Math.max(...members.map((row) => row.last_active || row.started_at || 0)),
      profiles,
      runState,
    });
  }
  return entries;
}

export const SESSION_LIST_SCOPE_STORAGE_KEY = "hermes.chatSessionList.profileScope";
export const SESSION_LIST_PENDING_RESUME_KEY = "hermes.chatSessionList.pendingResume";

function storage(): Storage | null {
  try {
    return window.localStorage ?? null;
  } catch {
    return null;
  }
}

export function readSessionListScope(): "all" | "current" {
  try {
    const stored = storage()?.getItem(SESSION_LIST_SCOPE_STORAGE_KEY);
    if (stored === "current" || stored === "all") return stored;
  } catch {
    // Private mode / blocked storage: fall through to the all-profiles default.
  }
  return "all";
}

export function writeSessionListScope(scope: "all" | "current"): void {
  try {
    storage()?.setItem(SESSION_LIST_SCOPE_STORAGE_KEY, scope);
  } catch {
    // Best-effort persistence.
  }
}

function sessionStore(): Storage | null {
  try {
    return window.sessionStorage ?? null;
  } catch {
    return null;
  }
}

export function writePendingSessionResume(sessionId: string | null): void {
  try {
    if (sessionId) sessionStore()?.setItem(SESSION_LIST_PENDING_RESUME_KEY, sessionId);
    else sessionStore()?.removeItem(SESSION_LIST_PENDING_RESUME_KEY);
  } catch {
    // Best-effort: a remount after profile switch still tries the in-memory path.
  }
}

export function takePendingSessionResume(): string | null {
  try {
    const value = sessionStore()?.getItem(SESSION_LIST_PENDING_RESUME_KEY) ?? null;
    if (value) sessionStore()?.removeItem(SESSION_LIST_PENDING_RESUME_KEY);
    return value;
  } catch {
    return null;
  }
}

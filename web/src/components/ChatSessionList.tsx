/**
 * ChatSessionList — a ChatGPT-style conversation switcher that sits beside
 * the embedded TUI on the dashboard Chat tab.
 *
 * It lists the most recent sessions for the active management profile, or
 * across every profile when the compact "All profiles" filter is on.
 * Selecting a row sets `/chat?resume=<id>`; ChatPage treats the resume
 * target as part of the PTY identity, so the change tears down the current
 * terminal child and respawns it resuming that conversation (see ChatPage.tsx).
 * A row that belongs to another profile also switches the dashboard profile
 * first. The "New session" action clears the resume param, which spawns a
 * fresh PTY.
 *
 * Best-effort, like ChatSidebar: a failed fetch surfaces a small inline
 * error with a retry affordance and the terminal pane keeps working.
 *
 * This is a navigation surface, NOT a session-management one — delete,
 * rename, export, and bulk actions live on the Sessions page. Keeping this
 * panel read-only (plus select / new) avoids duplicating that machinery and
 * keeps the chat context focused on switching conversations quickly.
 */

import { Button } from "@nous-research/ui/ui/components/button";
import { ListItem } from "@nous-research/ui/ui/components/list-item";
import { Spinner } from "@nous-research/ui/ui/components/spinner";
import { AlertCircle, ChevronDown, ChevronRight, MessageSquarePlus, Pause, Play, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router";

import { ChatWorkspacePicker } from "@/components/ChatWorkspacePicker";
import { useProfileScope } from "@/contexts/useProfileScope";
import { useI18n } from "@/i18n";
import { api } from "@/lib/api";
import {
  groupSessionsForSidebar,
  readSessionListScope,
  takePendingSessionResume,
  writePendingSessionResume,
  writeSessionListScope,
  type SidebarSession,
} from "@/lib/chat-session-clusters";
import { pauseSession, resumeSession } from "@/lib/session-run-control";
import { cn, timeAgo } from "@/lib/utils";

const SESSION_LIMIT = 30;
const SESSION_REFRESH_MS = 20_000;
interface ChatSessionListProps {
  /** Active resume target (the session currently shown in the terminal). */
  activeSessionId: string | null;
  /** Whether the Chat route is visible and should refresh its session list. */
  isActive?: boolean;
  /** Management profile from the dashboard switcher — scopes the listing. */
  profile?: string;
  className?: string;
  /** Optional callback fired after a row is picked (e.g. close mobile sheet). */
  onPicked?: () => void;
  /**
   * Starts a fresh chat. ChatPage supplies its `startFreshDashboardChat`,
   * which clears `?resume` AND bumps the reconnect nonce so a brand-new PTY
   * spawns even when the user is already on an unsaved fresh session. When
   * omitted, we fall back to clearing the resume param ourselves.
   */
  onNewChat?: () => void;
  /**
   * Workspace a FRESH chat starts in (absolute host path, "" = server
   * default). Owned by ChatPage, which sends it as `/api/pty?cwd=`; the
   * picker renders here beside "New chat" so the choice sits next to the
   * action it affects. Omit both to hide the picker.
   */
  workspaceCwd?: string;
  onWorkspaceChange?: (cwd: string) => void;
}

function rowLabel(session: SidebarSession, untitled: string): string {
  const title = session.title?.trim();
  if (title && title !== "Untitled") return title;
  const preview = session.preview?.trim();
  if (preview) return preview;
  return untitled;
}

function fillCount(template: string, count: number): string {
  return template.replace("{count}", String(count));
}

export function ChatSessionList({
  activeSessionId,
  isActive = true,
  profile,
  className,
  onPicked,
  onNewChat,
  workspaceCwd,
  onWorkspaceChange,
}: ChatSessionListProps) {
  const { t } = useI18n();
  const { currentProfile, profiles, setProfile } = useProfileScope();
  const [, setSearchParams] = useSearchParams();
  const [sessions, setSessions] = useState<SidebarSession[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Bumped to force a refetch (after switching, on Refresh, on mount).
  const [reloadNonce, setReloadNonce] = useState(0);
  const [listScope, setListScope] = useState<"all" | "current">(readSessionListScope);
  const [expandedClusters, setExpandedClusters] = useState<Record<string, boolean>>({});

  const activeProfile = profile || currentProfile || "default";
  const showAllProfiles = listScope === "all" && profiles.length > 1;
  const scopeKey = showAllProfiles ? "all" : (profile ?? "");

  // Monotonic request token: only the most recent fetch is allowed to
  // commit state, so a fast profile switch (or Refresh spam) can't land a
  // stale list out of order.
  const reqRef = useRef(0);

  const load = useCallback(() => {
    const myReq = ++reqRef.current;
    setLoading(true);
    setError(null);
    api
      .getSessions(SESSION_LIMIT, 0, scopeKey, "recent")
      .then((res) => {
        if (reqRef.current !== myReq) return;
        setSessions(res.sessions);
      })
      .catch((e: Error) => {
        if (reqRef.current !== myReq) return;
        setError(e.message || "failed to load sessions");
      })
      .finally(() => {
        if (reqRef.current === myReq) setLoading(false);
      });
  }, [scopeKey]);

  const reload = useCallback(() => setReloadNonce((n) => n + 1), []);

  useEffect(() => {
    if (!isActive) return;
    // Dashboard data surfaces fetch from an effect on mount + scope change;
    // keep this local and explicit until the shared lint profile is updated
    // for async loaders (matches FilesPage).
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load();
    // `reloadNonce` is a manual refetch trigger (Refresh button / row pick).
  }, [isActive, load, reloadNonce]);

  useEffect(() => {
    if (!isActive) return;
    const interval = window.setInterval(reload, SESSION_REFRESH_MS);
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") reload();
    };
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [isActive, reload]);

  const switchListScope = useCallback((next: "all" | "current") => {
    setListScope(next);
    writeSessionListScope(next);
  }, []);

  // Picking a row sets `/chat?resume=<id>`. A session owned by another
  // profile switches the dashboard profile first so the PTY resumes against
  // that profile's store. Re-picking the row already in the terminal is a
  // no-op (avoids a needless PTY teardown).
  const pick = useCallback(
    (session: SidebarSession) => {
      onPicked?.();
      const owner = session.profile || activeProfile;
      const needsProfileSwitch = !!owner && owner !== activeProfile;
      if (session.id === activeSessionId && !needsProfileSwitch) return;
      if (needsProfileSwitch) {
        // Persist across the remount that a profile switch can cause, then
        // apply `?resume=` after ProfileProvider rewrites the query string.
        writePendingSessionResume(session.id);
        setProfile(owner === currentProfile ? "" : owner);
        return;
      }
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          next.set("resume", session.id);
          return next;
        },
        { replace: false },
      );
    },
    [activeProfile, activeSessionId, currentProfile, onPicked, setProfile, setSearchParams],
  );

  useEffect(() => {
    const resumeId = takePendingSessionResume();
    if (!resumeId) return;
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.set("resume", resumeId);
        return next;
      },
      { replace: false },
    );
  }, [profile, setSearchParams]);


  // "New chat" prefers ChatPage's robust handler (clears resume + forces a
  // PTY respawn even from an already-fresh session). Fallback: clear the
  // resume param ourselves, which spawns a fresh PTY whenever one was being
  // resumed. Session management (delete/rename/export) lives on the Sessions
  // page; this panel only switches and starts conversations.
  const startNew = useCallback(() => {
    onPicked?.();
    if (onNewChat) {
      onNewChat();
      return;
    }
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.delete("resume");
        return next;
      },
      { replace: false },
    );
  }, [onNewChat, onPicked, setSearchParams]);

  const grouped = useMemo(
    () => (sessions ? groupSessionsForSidebar(sessions) : []),
    [sessions],
  );
  const activeClusterKey = sessions?.find((row) => row.id === activeSessionId)?.cluster_key?.trim() || "";

  const controlRun = async (session: SidebarSession, action: "pause" | "resume") => {
    const profile = session.profile || undefined;
    try {
      if (action === "pause") await pauseSession(session.id, profile);
      else await resumeSession(session.id, profile);
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "failed to update session");
    }
  };

  const renderRunDot = (state: SidebarSession["run_state"]) => {
    if (state === "running") {
      return (
        <span
          className="inline-block h-1.5 w-1.5 shrink-0 animate-pulse rounded-full bg-emerald-400"
          title={t.sessions.sessionRunning ?? "Running"}
          aria-label={t.sessions.sessionRunning ?? "Running"}
        />
      );
    }
    if (state === "paused") {
      return (
        <span
          className="inline-block h-1.5 w-1.5 shrink-0 rounded-full bg-amber-400/80"
          title={t.sessions.sessionPaused ?? "Paused"}
          aria-label={t.sessions.sessionPaused ?? "Paused"}
        />
      );
    }
    return null;
  };

  const renderSessionRow = (s: SidebarSession, nested = false) => {
    const isActive = s.id === activeSessionId;
    const canControl = s.run_state === "running" || s.run_state === "paused";
    return (
      <div key={`${s.profile ?? ""}:${s.id}`} className="group flex items-stretch gap-0.5">
      <ListItem
        onClick={() => pick(s)}
        aria-current={isActive ? "true" : undefined}
        className={cn(
          "min-w-0 flex-1 flex-col items-start gap-0.5 rounded px-2 py-1.5",
          "normal-case tracking-normal",
          nested && "pl-5",
          isActive
            ? "bg-primary/10 text-foreground border-l-2 border-primary"
            : "text-text-secondary hover:bg-midground/5 hover:text-foreground",
        )}
      >
        <span className="flex w-full min-w-0 items-center gap-1.5">
          {renderRunDot(s.run_state)}
          <span className="min-w-0 flex-1 truncate text-sm font-medium">
            {rowLabel(s, t.sessions.untitledSession)}
          </span>
          {showAllProfiles && s.profile && (
            <span className="shrink-0 rounded border border-current/20 px-1 py-px text-[0.625rem] uppercase tracking-wide text-text-tertiary">
              {s.profile}
            </span>
          )}
        </span>
        <span className="flex w-full items-center gap-1.5 text-[0.6875rem] text-text-tertiary">
          <span>{timeAgo(s.last_active)}</span>
          {s.message_count > 0 && (
            <>
              <span aria-hidden>·</span>
              <span>{s.message_count} msgs</span>
            </>
          )}
          {s.source && s.source !== "cli" && (
            <>
              <span aria-hidden>·</span>
              <span className="truncate">{s.source}</span>
            </>
          )}
        </span>
      </ListItem>
      {canControl && (
        <button
          type="button"
          className="shrink-0 self-center rounded px-1 py-1 text-text-tertiary opacity-0 hover:text-foreground group-hover:opacity-100 focus:opacity-100"
          aria-label={
            s.run_state === "paused"
              ? (t.sessions.resumeSession ?? "Resume")
              : (t.sessions.pauseSession ?? "Pause")
          }
          title={
            s.run_state === "paused"
              ? (t.sessions.resumeSession ?? "Resume")
              : (t.sessions.pauseSession ?? "Pause")
          }
          onClick={(event) => {
            event.preventDefault();
            event.stopPropagation();
            void controlRun(s, s.run_state === "paused" ? "resume" : "pause");
          }}
        >
          {s.run_state === "paused" ? <Play className="size-3.5" /> : <Pause className="size-3.5" />}
        </button>
      )}
      </div>
    );
  };

  const content = useMemo(() => {
    if (loading && sessions === null) {
      return (
        <div className="flex items-center justify-center gap-2 px-2 py-6 text-xs text-text-secondary">
          <Spinner /> {t.common.loading}
        </div>
      );
    }
    if (error) {
      return (
        <div className="flex flex-col items-start gap-2 px-2 py-4 text-xs">
          <div className="flex items-start gap-2 text-destructive">
            <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span className="wrap-break-word">{error}</span>
          </div>
          <Button size="sm" outlined onClick={reload} prefix={<RefreshCw />}>
            {t.common.retry}
          </Button>
        </div>
      );
    }
    if (!sessions || sessions.length === 0) {
      return (
        <div className="px-2 py-6 text-center text-xs text-text-secondary">
          {t.sessions.noSessions}
        </div>
      );
    }
    return (
      <div className="flex flex-col gap-0.5">
        {grouped.map((entry) => {
          if (entry.kind === "session") return renderSessionRow(entry.session);
          const expanded = expandedClusters[entry.key] ?? entry.key === activeClusterKey;
          return (
            <div key={entry.key} className="flex flex-col gap-0.5">
              <button
                type="button"
                onClick={() =>
                  setExpandedClusters((prev) => ({ ...prev, [entry.key]: !prev[entry.key] }))
                }
                aria-expanded={expanded}
                aria-label={
                  expanded
                    ? (t.sessions.collapseCluster ?? "Collapse cluster")
                    : (t.sessions.expandCluster ?? "Expand cluster")
                }
                className="flex w-full flex-col items-start gap-0.5 rounded px-2 py-1.5 text-left text-text-secondary hover:bg-midground/5 hover:text-foreground"
              >
                <span className="flex w-full min-w-0 items-center gap-1">
                  {expanded ? (
                    <ChevronDown className="size-3.5 shrink-0" />
                  ) : (
                    <ChevronRight className="size-3.5 shrink-0" />
                  )}
                  {renderRunDot(entry.runState)}
                  <span className="min-w-0 flex-1 truncate text-sm font-medium">
                    {entry.title}
                  </span>
                </span>
                <span className="flex w-full items-center gap-1.5 pl-4 text-[0.6875rem] text-text-tertiary">
                  <span>
                    {fillCount(
                      t.sessions.clusterSessions ?? "{count} sessions",
                      entry.sessions.length,
                    )}
                  </span>
                  {entry.profiles.length > 0 && (
                    <>
                      <span aria-hidden>·</span>
                      <span className="truncate">{entry.profiles.join(", ")}</span>
                    </>
                  )}
                  <span aria-hidden>·</span>
                  <span>{timeAgo(entry.lastActive)}</span>
                </span>
              </button>
              {expanded && entry.sessions.map((session) => renderSessionRow(session, true))}
            </div>
          );
        })}
      </div>
    );
    // renderSessionRow closes over pick/t/showAllProfiles; grouped + expandedClusters drive the tree.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeSessionId, error, expandedClusters, grouped, loading, pick, reload, sessions, showAllProfiles, t]);

  return (
    <aside
      className={cn(
        "flex h-full w-full min-w-0 shrink-0 flex-col overflow-hidden",
        className,
      )}
    >
      <div className="flex items-center justify-between gap-2 px-2 pb-2">
        <span className="text-display text-xs tracking-wider text-text-tertiary">
          {t.sessions.title}
        </span>
        <Button
          ghost
          size="icon"
          onClick={reload}
          aria-label={t.common.refresh}
          title={t.common.refresh}
          className="text-text-secondary hover:text-foreground"
        >
          <RefreshCw className={cn(loading && "animate-spin")} />
        </Button>
      </div>

      {profiles.length > 1 && (
        <div className="mx-2 mb-2 flex rounded border border-current/15 p-0.5 text-[0.6875rem]">
          <button
            type="button"
            onClick={() => switchListScope("current")}
            className={cn(
              "flex-1 rounded px-1.5 py-1",
              listScope === "current"
                ? "bg-primary/10 text-foreground"
                : "text-text-tertiary hover:text-foreground",
            )}
          >
            {t.sessions.currentProfileSessions ?? "This profile"}
          </button>
          <button
            type="button"
            onClick={() => switchListScope("all")}
            className={cn(
              "flex-1 rounded px-1.5 py-1",
              listScope === "all"
                ? "bg-primary/10 text-foreground"
                : "text-text-tertiary hover:text-foreground",
            )}
          >
            {t.sessions.allProfiles ?? "All profiles"}
          </button>
        </div>
      )}

      {onWorkspaceChange && (
        <ChatWorkspacePicker
          profile={profile}
          value={workspaceCwd ?? ""}
          onChange={onWorkspaceChange}
        />
      )}

      <Button
        outlined
        size="sm"
        onClick={startNew}
        prefix={<MessageSquarePlus />}
        className="mx-2 mb-2 justify-center"
      >
        {t.sessions.newChat}
      </Button>

      <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden px-1 pb-1">
        {content}
      </div>
    </aside>
  );
}

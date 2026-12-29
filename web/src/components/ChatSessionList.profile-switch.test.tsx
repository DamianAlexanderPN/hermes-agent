// @vitest-environment jsdom
// A sidebar pick must land on /chat?resume=<id> in one click, including when
// the row belongs to another profile and ProfileProvider rewrites ?profile=.

import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, useSearchParams } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const { getSessions, getProfiles, getActiveProfile } = vi.hoisted(() => ({
  getSessions: vi.fn(),
  getProfiles: vi.fn(),
  getActiveProfile: vi.fn(),
}));

vi.mock("@nous-research/ui/ui/components/button", () => ({
  Button: ({
    children,
    ghost,
    onClick,
    outlined,
    prefix,
    size,
    ...props
  }: React.ButtonHTMLAttributes<HTMLButtonElement> & {
    ghost?: boolean;
    outlined?: boolean;
    size?: string;
  }) => {
    void ghost;
    void outlined;
    void prefix;
    void size;
    return (
      <button type="button" onClick={onClick} {...props}>
        {children}
      </button>
    );
  },
}));

vi.mock("@nous-research/ui/ui/components/list-item", () => ({
  ListItem: ({ children, onClick, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) => (
    <button type="button" onClick={onClick} {...props}>
      {children}
    </button>
  ),
}));

vi.mock("@nous-research/ui/ui/components/spinner", () => ({
  Spinner: () => <span>Loading</span>,
}));

vi.mock("@/i18n", () => ({
  useI18n: () => ({
    t: {
      common: { loading: "Loading", refresh: "Refresh", retry: "Retry" },
      sessions: {
        newChat: "New chat",
        noSessions: "No sessions",
        title: "Sessions",
        untitledSession: "Untitled session",
        allProfiles: "All profiles",
        currentProfileSessions: "This profile",
        clusterSessions: "{count} sessions",
        expandCluster: "Expand cluster",
        collapseCluster: "Collapse cluster",
        pauseSession: "Pause",
        resumeSession: "Resume",
        sessionRunning: "Running",
        sessionPaused: "Paused",
      },
    },
  }),
}));

vi.mock("@/lib/api", () => ({
  api: { getSessions, getProfiles, getActiveProfile },
  setManagementProfile: vi.fn(),
}));

vi.mock("@/lib/session-run-control", () => ({
  pauseSession: vi.fn(async () => ({ ok: true })),
  resumeSession: vi.fn(async () => ({ ok: true })),
}));

vi.mock("@/lib/utils", () => ({
  cn: (...classes: Array<string | false | null | undefined>) => classes.filter(Boolean).join(" "),
  timeAgo: () => "just now",
}));

import { ChatSessionList } from "./ChatSessionList";
import { ProfileProvider } from "@/contexts/ProfileProvider";
import { useProfileScope } from "@/contexts/useProfileScope";

function session(id: string, title: string, profile: string) {
  return {
    id,
    source: "cli",
    model: null,
    title,
    started_at: 0,
    ended_at: null,
    last_active: 0,
    is_active: false,
    message_count: 3,
    tool_call_count: 0,
    input_tokens: 0,
    output_tokens: 0,
    preview: null,
    profile,
  };
}

function ChatListFromScope() {
  const { profile } = useProfileScope();
  const [params] = useSearchParams();
  return (
    <>
      <ChatSessionList activeSessionId={params.get("resume")} profile={profile} />
      <div data-testid="search">{params.toString()}</div>
      <div data-testid="profile">{profile}</div>
    </>
  );
}

describe("ChatSessionList profile-aware resume", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    getSessions.mockReset();
    getProfiles.mockReset();
    getActiveProfile.mockReset();
    getProfiles.mockResolvedValue({
      profiles: [{ name: "default" }, { name: "tim" }],
    });
    getActiveProfile.mockResolvedValue({ current: "default", active: "default" });
    window.localStorage?.clear();
    window.sessionStorage?.clear();
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    container.remove();
  });

  async function renderList(entry = "/chat") {
    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={[entry]}>
          <ProfileProvider>
            <ChatListFromScope />
          </ProfileProvider>
        </MemoryRouter>,
      );
    });
  }

  function search(): string {
    return container.querySelector('[data-testid="search"]')?.textContent ?? "";
  }

  function clickRow(title: string) {
    const row = Array.from(container.querySelectorAll("button")).find((button) =>
      button.textContent?.includes(title),
    );
    expect(row).toBeTruthy();
    row?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  }

  it("opens a same-profile session on the first click", async () => {
    getSessions.mockResolvedValue({
      sessions: [session("default-1", "Default work", "default")],
      total: 1,
      limit: 30,
      offset: 0,
    });

    await renderList("/chat");
    await act(async () => {
      clickRow("Default work");
    });

    expect(search()).toContain("resume=default-1");
  });

  it("opens a foreign-profile session on the first click", async () => {
    getSessions.mockResolvedValue({
      sessions: [session("tim-1", "Tim work", "tim")],
      total: 1,
      limit: 30,
      offset: 0,
    });

    await renderList("/chat");
    await act(async () => {
      clickRow("Tim work");
    });

    expect(container.querySelector('[data-testid="profile"]')?.textContent).toBe("tim");
    expect(search()).toContain("profile=tim");
    expect(search()).toContain("resume=tim-1");
  });

  it("opens a clustered foreign-profile session on the first click", async () => {
    getSessions.mockResolvedValue({
      sessions: [
        {
          ...session("finish", "VPIM PR #591 Finish", "tim"),
          cluster_key: "pr:591",
          cluster_title: "PR #591",
        },
        {
          ...session("review", "VPIM PR #591 Dev-Review", "devin"),
          cluster_key: "pr:591",
          cluster_title: "PR #591",
        },
      ],
      total: 2,
      limit: 30,
      offset: 0,
    });
    getProfiles.mockResolvedValue({
      profiles: [{ name: "default" }, { name: "tim" }, { name: "devin" }],
    });

    await renderList("/chat");

    const cluster = Array.from(container.querySelectorAll("button")).find((button) =>
      button.textContent?.includes("PR #591"),
    );
    expect(cluster).toBeTruthy();
    await act(async () => {
      cluster?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    await act(async () => {
      clickRow("VPIM PR #591 Finish");
    });

    expect(container.querySelector('[data-testid="profile"]')?.textContent).toBe("tim");
    expect(search()).toContain("resume=finish");
  });

  it("opens a default-profile session after another profile was active", async () => {
    getSessions.mockResolvedValue({
      sessions: [session("default-1", "Default work", "default")],
      total: 1,
      limit: 30,
      offset: 0,
    });

    await renderList("/chat?profile=tim");
    await act(async () => {
      clickRow("Default work");
    });

    expect(container.querySelector('[data-testid="profile"]')?.textContent).toBe("");
    expect(search()).toContain("resume=default-1");
    expect(search()).not.toContain("profile=tim");
  });
});

import { describe, expect, it } from "vitest";

import { groupSessionsForSidebar, type SidebarSession } from "./chat-session-clusters";

function session(partial: Partial<SidebarSession> & Pick<SidebarSession, "id">): SidebarSession {
  return {
    source: "cli",
    model: null,
    title: partial.title ?? partial.id,
    started_at: 0,
    ended_at: null,
    last_active: partial.last_active ?? 0,
    is_active: false,
    message_count: 1,
    tool_call_count: 0,
    input_tokens: 0,
    output_tokens: 0,
    preview: null,
    ...partial,
  };
}

describe("groupSessionsForSidebar", () => {
  it("keeps unclustered rows in list order", () => {
    const rows = [session({ id: "a" }), session({ id: "b" })];
    expect(groupSessionsForSidebar(rows).map((entry) => entry.kind)).toEqual([
      "session",
      "session",
    ]);
  });

  it("groups rows that share a cluster_key and keeps the first position", () => {
    const rows = [
      session({
        id: "tim-1",
        title: "VPIM PR #591 Finish",
        cluster_key: "pr:591",
        cluster_title: "PR #591",
        profile: "tim",
        last_active: 30,
        run_state: "running",
      }),
      session({ id: "solo", title: "Other work", last_active: 20 }),
      session({
        id: "devin-1",
        title: "VPIM PR #591 review",
        cluster_key: "pr:591",
        cluster_title: "PR #591",
        profile: "devin",
        last_active: 10,
      }),
    ];
    const grouped = groupSessionsForSidebar(rows);
    expect(grouped).toHaveLength(2);
    expect(grouped[0]).toMatchObject({
      kind: "cluster",
      key: "pr:591",
      title: "PR #591",
      lastActive: 30,
      profiles: ["tim", "devin"],
      runState: "running",
    });
    expect(grouped[0].kind === "cluster" && grouped[0].sessions.map((row) => row.id)).toEqual([
      "tim-1",
      "devin-1",
    ]);
    expect(grouped[1]).toMatchObject({ kind: "session", session: { id: "solo" } });
  });

  it("does not cluster a singleton cluster_key", () => {
    const rows = [
      session({ id: "only", cluster_key: "pr:1", cluster_title: "PR #1" }),
    ];
    expect(groupSessionsForSidebar(rows)).toEqual([{ kind: "session", session: rows[0] }]);
  });
});

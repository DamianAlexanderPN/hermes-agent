import { fetchJSON } from "@/lib/api";

export function pauseSession(id: string, profile?: string) {
  const query = profile ? `?profile=${encodeURIComponent(profile)}` : "";
  return fetchJSON<{ ok: boolean; session_id: string; run_state: string }>(
    `/api/sessions/${encodeURIComponent(id)}/pause${query}`,
    { method: "POST" },
  );
}

export function resumeSession(id: string, profile?: string) {
  const query = profile ? `?profile=${encodeURIComponent(profile)}` : "";
  return fetchJSON<{ ok: boolean; session_id: string; run_state: string }>(
    `/api/sessions/${encodeURIComponent(id)}/resume${query}`,
    { method: "POST" },
  );
}

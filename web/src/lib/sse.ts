/**
 * Minimal SSE text-frame parsing (v2.0.14-rc6).
 *
 * The engine's POST /api/v1/ai/chat/stream emits `data: {json}\n\n` frames
 * (see engine/api/ai.py chat_stream). Browsers' EventSource cannot POST, so
 * api.chatStream() reads the fetch body manually and hands every accumulated
 * buffer through this parser. Pure functions — unit-tested in
 * web/src/lib/__tests__/sse.test.ts.
 */

/**
 * Split an accumulated SSE buffer into COMPLETE frames and the trailing
 * partial frame. Frames are separated by a blank line ("\n\n"); the last
 * element after a split is always the (possibly incomplete) remainder.
 */
export function extractSseFrames(buffer: string): { frames: string[]; rest: string } {
  const parts = buffer.split("\n\n");
  const rest = parts.pop() ?? "";
  const frames = parts.filter((f) => f.trim().length > 0);
  return { frames, rest };
}

/**
 * Extract the JSON payload of one SSE frame. Only `data:` lines are
 * meaningful here (the engine sends no event:/id: fields); multi-line data
 * payloads are joined with newlines per the SSE spec. Returns null for
 * frames without data or with unparseable JSON — callers skip them.
 */
export function parseSseData(frame: string): unknown | null {
  const dataLines = frame
    .split("\n")
    .filter((line) => line.startsWith("data:"))
    .map((line) => line.slice(5).trimStart());
  if (dataLines.length === 0) return null;
  const raw = dataLines.join("\n");
  try {
    return JSON.parse(raw) as unknown;
  } catch {
    return null;
  }
}

/**
 * v2.0.14-rc6: SSE frame parser for the progressive assistant stream
 * (POST /api/v1/ai/chat/stream) — engine/api/ai.py chat_stream emits
 * `data: {json}\n\n` frames; EventSource cannot POST so api.chatStream()
 * reads the fetch body manually through these pure helpers.
 */
import { describe, expect, it } from "vitest";

import { extractSseFrames, parseSseData } from "@/lib/sse";

describe("extractSseFrames", () => {
  it("splits complete frames and keeps the trailing partial", () => {
    const buf = 'data: {"type":"ping"}\n\ndata: {"type":"del';
    const { frames, rest } = extractSseFrames(buf);
    expect(frames).toEqual(['data: {"type":"ping"}']);
    expect(rest).toBe('data: {"type":"del');
  });

  it("returns no frames for a buffer with no blank line yet", () => {
    const { frames, rest } = extractSseFrames('data: {"type":"delta","text":"corpus"}');
    expect(frames).toEqual([]);
    expect(rest).toBe('data: {"type":"delta","text":"corpus"}');
  });

  it("drops whitespace-only frames between events", () => {
    const buf = 'data: {"a":1}\n\n\n\ndata: {"b":2}\n\n';
    const { frames, rest } = extractSseFrames(buf);
    expect(frames).toEqual(['data: {"a":1}', 'data: {"b":2}']);
    expect(rest).toBe("");
  });

  it("handles a buffer that arrives in many tiny network chunks", () => {
    const full = 'data: {"type":"delta","text":"hello"}\n\ndata: {"type":"final"}\n\n';
    let rest = "";
    const frames: string[] = [];
    for (const chunk of full.match(/.{1,3}/gs) ?? []) {
      const parsed = extractSseFrames(rest + chunk);
      rest = parsed.rest;
      frames.push(...parsed.frames);
    }
    expect(frames).toEqual([
      'data: {"type":"delta","text":"hello"}',
      'data: {"type":"final"}',
    ]);
    expect(rest).toBe("");
  });
});

describe("parseSseData", () => {
  it("parses the JSON payload of a data frame", () => {
    expect(parseSseData('data: {"type":"delta","text":"مرحبا"}')).toEqual({
      type: "delta",
      text: "مرحبا",
    });
  });

  it("joins multi-line data payloads per the SSE spec", () => {
    expect(parseSseData('data: {"a":\ndata: 1}')).toEqual({ a: 1 });
  });

  it("returns null for frames without data lines or bad JSON", () => {
    expect(parseSseData(": keep-alive comment")).toBeNull();
    expect(parseSseData("data: not-json")).toBeNull();
    expect(parseSseData("")).toBeNull();
  });
});

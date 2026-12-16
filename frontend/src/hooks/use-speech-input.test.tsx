import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { appendSpeech, speechLanguage, type SpeechRecognizer, type SpeechResultEvent } from "@/lib/speech";

import { useSpeechInput } from "./use-speech-input";

class FakeRecognizer implements SpeechRecognizer {
  static last: FakeRecognizer;
  lang = "";
  continuous = false;
  interimResults = false;
  onresult: SpeechRecognizer["onresult"] = null;
  onerror: SpeechRecognizer["onerror"] = null;
  onend: SpeechRecognizer["onend"] = null;
  start = vi.fn();
  stop = vi.fn();
  abort = vi.fn();
  constructor() {
    FakeRecognizer.last = this;
  }
  hear(...items: [text: string, isFinal: boolean][]) {
    const results = items.map(([transcript, isFinal]) => ({ isFinal, 0: { transcript } }));
    this.onresult?.({ resultIndex: 0, results } as SpeechResultEvent);
  }
}

describe("speech helpers", () => {
  it("appends spoken text with one space and respects the limit", () => {
    expect(appendSpeech("", " use a hash map ", 100)).toBe("use a hash map");
    expect(appendSpeech("First,", "use a map", 100)).toBe("First, use a map");
    expect(appendSpeech("First\n", "use a map", 100)).toBe("First\nuse a map");
    expect(appendSpeech("typed", "  ", 100)).toBe("typed");
    expect(appendSpeech("abc", "defgh", 6)).toBe("abc de");
  });
  it("listens for English whatever the browser language is", () => {
    expect(speechLanguage("en-GB")).toBe("en-GB");
    expect(speechLanguage("hi-IN")).toBe("en-IN");
    expect(speechLanguage(undefined)).toBe("en-IN");
  });
});

describe("useSpeechInput", () => {
  const onText = vi.fn();
  const onError = vi.fn();
  const setup = () => renderHook(() => useSpeechInput({ onText, onError }));

  beforeEach(() => {
    onText.mockReset();
    onError.mockReset();
    vi.useFakeTimers();
    vi.stubGlobal("webkitSpeechRecognition", FakeRecognizer);
  });
  afterEach(() => vi.useRealTimers());

  it("reports no support when the browser has no recognizer", () => {
    vi.stubGlobal("webkitSpeechRecognition", undefined);
    expect(setup().result.current.supported).toBe(false);
  });

  it("shows unsettled words and hands over settled ones", () => {
    const { result } = setup();
    act(() => result.current.start());
    expect(result.current.listening).toBe(true);
    act(() => FakeRecognizer.last.hear(["use a hash map", true], [" because", false]));
    expect(onText).toHaveBeenCalledExactlyOnceWith("use a hash map");
    expect(result.current.interim).toBe("because");
  });

  it("keeps listening through a pause", () => {
    const { result } = setup();
    act(() => result.current.start());
    vi.advanceTimersByTime(5000);
    act(() => FakeRecognizer.last.onend?.());
    expect(FakeRecognizer.last.start).toHaveBeenCalledTimes(2);
    expect(result.current.listening).toBe(true);
  });

  it("keeps the last words when stopped, and does not restart", () => {
    const { result } = setup();
    act(() => result.current.start());
    act(() => result.current.stop());
    act(() => FakeRecognizer.last.hear(["last words", true]));
    act(() => FakeRecognizer.last.onend?.());
    expect(onText).toHaveBeenCalledWith("last words");
    expect(result.current.listening).toBe(false);
    expect(FakeRecognizer.last.start).toHaveBeenCalledTimes(1);
  });

  it("explains a blocked microphone and stops", () => {
    const { result } = setup();
    act(() => result.current.start());
    act(() => FakeRecognizer.last.onerror?.({ error: "not-allowed" }));
    expect(onError).toHaveBeenCalledWith(expect.stringMatching(/microphone access is blocked/i));
    expect(result.current.listening).toBe(false);
  });

  it("gives up instead of restarting forever", () => {
    const { result } = setup();
    act(() => result.current.start());
    for (let i = 0; i < 3; i++) act(() => FakeRecognizer.last.onend?.());
    expect(onError).toHaveBeenCalledTimes(1);
    expect(result.current.listening).toBe(false);
  });

  it("releases the microphone on cancel and when leaving the page", () => {
    const { result, unmount } = setup();
    act(() => result.current.start());
    const first = FakeRecognizer.last;
    act(() => result.current.cancel());
    expect(first.abort).toHaveBeenCalled();
    act(() => result.current.start());
    unmount();
    expect(FakeRecognizer.last.abort).toHaveBeenCalled();
  });
});

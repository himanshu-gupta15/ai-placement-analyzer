"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";

import { type SpeechRecognizer, speechErrorMessage, speechLanguage, speechRecognizerClass } from "@/lib/speech";

/** Give up if the browser keeps ending recognition this soon after starting it. */
const QUICK_END_MS = 1000;
const MAX_QUICK_ENDS = 3;

const noSubscription = () => () => {};

/**
 * Speech to text with the browser's own recognizer. Audio never reaches our servers.
 *
 * Browsers end recognition after a pause, so it is restarted until the user stops it.
 * `interim` holds words the browser is still deciding on; `onText` gets settled ones.
 */
export function useSpeechInput({ onText, onError }: { onText: (text: string) => void; onError: (message: string) => void }) {
  const supported = useSyncExternalStore(noSubscription, () => speechRecognizerClass() !== null, () => false);
  const [listening, setListening] = useState(false);
  const [interim, setInterim] = useState("");
  const active = useRef<SpeechRecognizer | null>(null);
  const callbacks = useRef({ onText, onError });

  useEffect(() => {
    callbacks.current = { onText, onError };
  });

  /** Stop at once and ignore anything the browser still sends. */
  const cancel = useCallback(() => {
    const recognizer = active.current;
    active.current = null;
    if (recognizer) {
      recognizer.onresult = recognizer.onerror = recognizer.onend = null;
      recognizer.abort();
    }
    setListening(false);
    setInterim("");
  }, []);

  useEffect(() => cancel, [cancel]);

  const start = useCallback(() => {
    const Recognizer = speechRecognizerClass();
    if (!Recognizer || active.current) return;
    const recognizer = new Recognizer();
    recognizer.lang = speechLanguage(navigator.language);
    // Chrome on Android repeats earlier results in continuous mode; restarting covers it.
    recognizer.continuous = !/android/i.test(navigator.userAgent);
    recognizer.interimResults = true;
    let startedAt = Date.now();
    let quickEnds = 0;

    const fail = (message: string | null) => {
      cancel();
      if (message) callbacks.current.onError(message);
    };
    recognizer.onresult = (event) => {
      let pending = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const result = event.results[i];
        if (result.isFinal) callbacks.current.onText(result[0].transcript);
        else pending += result[0].transcript;
      }
      setInterim(pending.trim());
    };
    recognizer.onerror = ({ error }) => {
      const message = speechErrorMessage(error);
      if (message) fail(message);
    };
    recognizer.onend = () => {
      setInterim("");
      quickEnds = Date.now() - startedAt < QUICK_END_MS ? quickEnds + 1 : 0;
      if (quickEnds >= MAX_QUICK_ENDS) return fail(speechErrorMessage("unknown"));
      startedAt = Date.now();
      try {
        recognizer.start();
      } catch {
        fail(speechErrorMessage("unknown"));
      }
    };

    active.current = recognizer;
    try {
      recognizer.start();
      setListening(true);
    } catch {
      fail(speechErrorMessage("unknown"));
    }
  }, [cancel]);

  /** Stop listening but keep the last words, which the browser settles after stopping. */
  const stop = useCallback(() => {
    const recognizer = active.current;
    if (!recognizer) return;
    recognizer.onend = cancel;
    recognizer.stop();
    setListening(false);
  }, [cancel]);

  return { supported, listening, interim, start, stop, cancel };
}

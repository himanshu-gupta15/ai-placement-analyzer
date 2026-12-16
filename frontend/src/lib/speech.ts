/** Minimal types for the browser's speech recognition, which TypeScript's DOM lib lacks. */
export interface SpeechResultEvent {
  resultIndex: number;
  results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }>;
}

export interface SpeechRecognizer {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((event: SpeechResultEvent) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}

type RecognizerClass = new () => SpeechRecognizer;

export function speechRecognizerClass(): RecognizerClass | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as { SpeechRecognition?: RecognizerClass; webkitSpeechRecognition?: RecognizerClass };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

/** Interviews are in English: use the visitor's own English accent, else Indian English. */
export function speechLanguage(preferred: string | undefined): string {
  return preferred && /^en-/i.test(preferred) ? preferred : "en-IN";
}

/** Adds spoken text after what is already there, within the answer limit. */
export function appendSpeech(answer: string, spoken: string, maxChars: number): string {
  const text = spoken.trim();
  if (!text) return answer;
  const separator = !answer || /\s$/.test(answer) ? "" : " ";
  return (answer + separator + text).slice(0, maxChars);
}

/** A message for errors the user can act on; null for ones that need no message. */
export function speechErrorMessage(code: string): string | null {
  switch (code) {
    case "aborted":
    case "no-speech":
      return null;
    case "not-allowed":
      return "Microphone access is blocked. Allow it in your browser's site settings, then try again.";
    case "audio-capture":
      return "No microphone was found. Connect one, or type your answer.";
    case "network":
    case "service-not-allowed":
      return "Your browser's speech service isn't available right now. Try again, or type your answer.";
    default:
      return "Voice input stopped working. Try again, or type your answer.";
  }
}

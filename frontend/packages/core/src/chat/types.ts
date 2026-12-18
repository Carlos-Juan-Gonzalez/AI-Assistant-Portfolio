/**
 * Chat contracts (types only, no implementation). They are independent of the
 * LLM provider: a transport adapts whatever the backend streams into these
 * events.
 */
import type { GuideAnchorId } from "../guide";
import type { SectionId } from "../sections/registry";

/** How the chat is presented around the page. */
export const PRESENTATION_MODES = [
  "centered",
  "docked-left",
  "docked-right",
  "floating",
  "guide",
] as const;
export type PresentationMode = (typeof PRESENTATION_MODES)[number];

export type ChatMessageRole = "user" | "assistant";

export interface ChatMessage {
  readonly id: string;
  readonly role: ChatMessageRole;
  readonly content: string;
}

/** Take the user to a registry section (the registry is the allow-list). */
export interface NavigateAction {
  readonly type: "navigate";
  readonly section: SectionId;
  /** Path params of the section, e.g. { id: "42" } for "project". */
  readonly params?: Readonly<Record<string, string>>;
}

/** Point at an element marked with data-guide and explain it. */
export interface PointAtAction {
  readonly type: "point_at";
  readonly target: GuideAnchorId;
  readonly text: string;
}

export type ChatAction = NavigateAction | PointAtAction;

/** Events streamed by a transport while the assistant answers. */
export type ChatEvent =
  | { readonly type: "text_delta"; readonly messageId: string; readonly delta: string }
  | { readonly type: "message_end"; readonly messageId: string }
  | {
      readonly type: "error";
      readonly code: string;
      readonly message: string;
      readonly retryable: boolean;
    }
  | { readonly type: "action"; readonly messageId: string; readonly action: ChatAction };

export interface ChatRequest {
  readonly conversationId?: string;
  readonly messages: readonly ChatMessage[];
  /** Where the user is, so the assistant can refer to the current page. */
  readonly context?: { readonly section: SectionId };
}

/**
 * Structural subset of AbortSignal (core has no DOM types; web and React
 * Native AbortSignals both satisfy it).
 */
export interface CancellationSignal {
  readonly aborted: boolean;
  addEventListener(type: "abort", listener: () => void): void;
  removeEventListener(type: "abort", listener: () => void): void;
}

export interface ChatTransport {
  /** Sends the request and yields events until message_end or error. */
  send(request: ChatRequest, options?: { signal?: CancellationSignal }): AsyncIterable<ChatEvent>;
}

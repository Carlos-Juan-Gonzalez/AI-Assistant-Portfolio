import type { LayoutSide } from "@personal-ai/core";

/**
 * Reserved place for the chat (see the chat contracts in @personal-ai/core:
 * transport, actions, presentation modes). Intentionally empty for now.
 */
export function ChatSlot({ side }: { side: LayoutSide }) {
  return <aside data-layout-slot="chat" data-side={side} hidden />;
}

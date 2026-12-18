import {
  MASCOT_BODY,
  MASCOT_FACES,
  MASCOT_STROKE_WIDTH,
  MASCOT_VIEWBOX,
  type MascotState,
} from "@personal-ai/core/mascot";
import type { SVGProps } from "react";

import { cn } from "@/lib/utils";

export interface MascotProps extends Omit<SVGProps<SVGSVGElement>, "children" | "viewBox"> {
  state?: MascotState;
  /** Accessible name; without it the icon is decorative (aria-hidden). */
  title?: string;
}

/**
 * The chat mascot as an icon. Its shapes come from @personal-ai/core/mascot
 * (single source). The body uses currentColor (text-mascot by default) and
 * the face the --mascot-foreground token, so it adapts to light and dark.
 */
export function Mascot({ state = "idle", title, className, ...props }: MascotProps) {
  const face = MASCOT_FACES[state];
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox={MASCOT_VIEWBOX}
      role={title ? "img" : undefined}
      aria-hidden={title ? undefined : true}
      data-mascot-state={state}
      className={cn("text-mascot", className)}
      {...props}
    >
      {title ? <title>{title}</title> : null}
      <circle {...MASCOT_BODY} fill="currentColor" />
      <g fill="var(--mascot-foreground)">
        {face.eyes.map((eye) => (
          <circle key={`${eye.cx}-${eye.cy}`} {...eye} />
        ))}
      </g>
      <path
        d={face.mouth}
        fill="none"
        stroke="var(--mascot-foreground)"
        strokeWidth={MASCOT_STROKE_WIDTH}
        strokeLinecap="round"
      />
    </svg>
  );
}

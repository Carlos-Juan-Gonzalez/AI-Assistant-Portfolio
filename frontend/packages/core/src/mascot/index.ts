/**
 * The chat mascot's geometry: the single source of its SVG. Each client draws
 * it with its own renderer (React DOM on web, react-native-svg on mobile).
 * Replace these shapes to change the character; new states (e.g. thinking,
 * talking) are added to MascotState and get their own face shapes.
 */
export const MASCOT_VIEWBOX = "0 0 64 64";

export const MASCOT_STATES = ["idle"] as const;
export type MascotState = (typeof MASCOT_STATES)[number];

export interface MascotCircle {
  readonly cx: number;
  readonly cy: number;
  readonly r: number;
}

export interface MascotFace {
  readonly eyes: readonly MascotCircle[];
  /** SVG path data, drawn as a stroke. */
  readonly mouth: string;
}

export const MASCOT_BODY: MascotCircle = { cx: 32, cy: 32, r: 28 };
export const MASCOT_STROKE_WIDTH = 4;

export const MASCOT_FACES: Record<MascotState, MascotFace> = {
  idle: {
    eyes: [
      { cx: 23, cy: 27, r: 4 },
      { cx: 41, cy: 27, r: 4 },
    ],
    mouth: "M21 38 Q32 48 43 38",
  },
};

export interface MascotColors {
  readonly body: string;
  readonly face: string;
}

/**
 * Standalone SVG markup (e.g. for a favicon), with explicit colours. With
 * `dark`, a prefers-color-scheme media query switches to those colours.
 */
export function mascotSvgMarkup(
  colors: { light: MascotColors; dark?: MascotColors },
  state: MascotState = "idle",
): string {
  const face = MASCOT_FACES[state];
  const { cx, cy, r } = MASCOT_BODY;
  const darkRule = colors.dark
    ? `@media (prefers-color-scheme: dark){.b{fill:${colors.dark.body}}.f{fill:${colors.dark.face};stroke:${colors.dark.face}}}`
    : "";
  const eyes = face.eyes
    .map((eye) => `<circle class="f" cx="${eye.cx}" cy="${eye.cy}" r="${eye.r}"/>`)
    .join("");
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${MASCOT_VIEWBOX}">` +
    `<style>.b{fill:${colors.light.body}}.f{fill:${colors.light.face};stroke:${colors.light.face}}${darkRule}</style>` +
    `<circle class="b" cx="${cx}" cy="${cy}" r="${r}"/>` +
    `<g stroke-width="0">${eyes}</g>` +
    `<path class="f" d="${face.mouth}" style="fill:none" stroke-width="${MASCOT_STROKE_WIDTH}" stroke-linecap="round"/>` +
    `</svg>`
  );
}

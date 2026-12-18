import { colorTokens } from "@personal-ai/tokens";
import { mascotSvgMarkup } from "@personal-ai/core/mascot";

/** Uses the mascot (same shapes and tokens as <Mascot>) as the favicon, light and dark. */
export function setMascotFavicon(): void {
  const svg = mascotSvgMarkup({
    light: { body: colorTokens.light.mascot, face: colorTokens.light["mascot-foreground"] },
    dark: { body: colorTokens.dark.mascot, face: colorTokens.dark["mascot-foreground"] },
  });
  let link = document.querySelector<HTMLLinkElement>('link[rel="icon"]');
  if (!link) {
    link = document.createElement("link");
    link.rel = "icon";
    document.head.append(link);
  }
  link.type = "image/svg+xml";
  link.href = `data:image/svg+xml,${encodeURIComponent(svg)}`;
}

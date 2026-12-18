/**
 * Guide anchors (contract only). Elements the chat may point at in the future
 * are marked with data-guide="<id>" on web (e.g. data-guide="page-projects").
 * Ids are stable, kebab-case and unique per page. No anchor registry or
 * positioning exists yet.
 */
export const GUIDE_ATTRIBUTE = "data-guide";

/** Value of a data-guide attribute. */
export type GuideAnchorId = string;

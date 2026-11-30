import type { UiBlocks } from './prefs';

export const FOOTER_ROW_H = 36;

export function footerHeightPx(blocks: UiBlocks): number {
  const rows = (blocks.footerMetrics ? 1 : 0) + (blocks.footerStatus ? 1 : 0);
  return rows * FOOTER_ROW_H;
}

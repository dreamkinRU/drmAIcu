import { useSyncExternalStore } from 'react';
import { storage, STORAGE_KEYS } from './storage';

export type Lang = 'ru' | 'en';
export type Theme = 'dark' | 'light';
export type ViewMode = 'comfort' | 'compact';

export interface UiBlocks {
  rail: boolean;
  headerDisks: boolean;
  headerBell: boolean;
  headerVersion: boolean;
  headerUpdate: boolean;
  footerMetrics: boolean;
  footerStatus: boolean;
}

export type SkinCards = 'row3' | 'stats' | 'split';
export type SkinBranches = 'table' | 'cards' | 'compact';
export type SkinProcesses = 'accordion' | 'table' | 'chips';

export interface UpdateSkins {
  /** Верхние блоки мастера (Коммиты / PR открыты / PR залиты). */
  cards: SkinCards;
  /** Таблица «PR на ветках». */
  branches: SkinBranches;
  /** Блок «Процессы». */
  processes: SkinProcesses;
}

export interface UiPrefs {
  language: Lang;
  theme: Theme;
  view: ViewMode;
  railCollapsed: boolean;
  railWidth: number;
  skins: UpdateSkins;
  updatesOverviewPollTimeoutSec: number;
  updatesPollActiveSec: number;
  updatesPollIdleSec: number;
  updatesLocalPollSec: number;
  versionsFetchTimeoutSec: number;
  restartWaitTimeoutSec: number;
  resourcesPollSec: number;
  logsPollSec: number;
  otpPollSec: number;
  logsTailLines: number;
  blocks: UiBlocks;
}

export const DEFAULT_PREFS: UiPrefs = {
  language: 'ru',
  theme: 'dark',
  view: 'comfort',
  railCollapsed: false,
  railWidth: 240,
  skins: { cards: 'row3', branches: 'table', processes: 'accordion' },
  updatesOverviewPollTimeoutSec: 10,
  updatesPollActiveSec: 5,
  updatesPollIdleSec: 30,
  updatesLocalPollSec: 30,
  versionsFetchTimeoutSec: 10,
  restartWaitTimeoutSec: 300,
  resourcesPollSec: 30,
  logsPollSec: 30,
  otpPollSec: 30,
  logsTailLines: 200,
  blocks: {
    rail: true,
    headerDisks: true,
    headerBell: true,
    headerVersion: true,
    headerUpdate: true,
    footerMetrics: true,
    footerStatus: true,
  },
};

function loadPrefs(): UiPrefs {
  try {
    const raw = storage.get(STORAGE_KEYS.UI_PREFS);
    if (!raw) return { ...DEFAULT_PREFS, blocks: { ...DEFAULT_PREFS.blocks } };
    const parsed = JSON.parse(raw);
    const merged = {
      ...DEFAULT_PREFS,
      ...parsed,
      blocks: { ...DEFAULT_PREFS.blocks, ...(parsed.blocks || {}) },
      skins: { ...DEFAULT_PREFS.skins, ...(parsed.skins || {}) },
    };
    const skinChoices: Array<[keyof UpdateSkins, string[]]> = [
      ['cards', ['row3', 'stats', 'split']],
      ['branches', ['table', 'cards', 'compact']],
      ['processes', ['accordion', 'table', 'chips']],
    ];
    for (const [key, allowed] of skinChoices) {
      if (!allowed.includes(merged.skins[key])) merged.skins[key] = DEFAULT_PREFS.skins[key];
    }
    if (typeof merged.railWidth !== 'number' || !(merged.railWidth >= 56 && merged.railWidth <= 420)) {
      merged.railWidth = DEFAULT_PREFS.railWidth;
    }
    if (typeof merged.updatesOverviewPollTimeoutSec !== 'number' || !(merged.updatesOverviewPollTimeoutSec >= 3 && merged.updatesOverviewPollTimeoutSec <= 60)) {
      merged.updatesOverviewPollTimeoutSec = DEFAULT_PREFS.updatesOverviewPollTimeoutSec;
    }
    const ranges: Array<[keyof UiPrefs, number, number]> = [
      ['updatesPollActiveSec', 3, 60],
      ['updatesPollIdleSec', 10, 300],
      ['updatesLocalPollSec', 0, 300],
      ['versionsFetchTimeoutSec', 3, 60],
      ['restartWaitTimeoutSec', 60, 900],
      ['resourcesPollSec', 5, 300],
      ['logsPollSec', 5, 300],
      ['otpPollSec', 5, 300],
      ['logsTailLines', 50, 2000],
    ];
    for (const [key, lo, hi] of ranges) {
      if (typeof merged[key] !== 'number' || !(merged[key] >= lo && merged[key] <= hi)) {
        (merged as Record<string, unknown>)[key] = DEFAULT_PREFS[key];
      }
    }
    return merged;
  } catch {
    return { ...DEFAULT_PREFS, blocks: { ...DEFAULT_PREFS.blocks } };
  }
}

let current = loadPrefs();
const listeners = new Set<() => void>();

function applyToDom(prefs: UiPrefs): void {
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.theme = prefs.theme;
    document.documentElement.dataset.view = prefs.view;
    document.documentElement.dataset.lang = prefs.language;
  }
}

applyToDom(current);

export function getPrefs(): UiPrefs {
  return current;
}

export function subscribePrefs(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function updatePrefs(patch: Partial<Omit<UiPrefs, 'blocks' | 'skins'>> & { blocks?: Partial<UiBlocks>; skins?: Partial<UpdateSkins> }): void {
  current = {
    ...current,
    ...patch,
    blocks: { ...current.blocks, ...(patch.blocks || {}) },
    skins: { ...current.skins, ...(patch.skins || {}) },
  };
  storage.set(STORAGE_KEYS.UI_PREFS, JSON.stringify(current));
  applyToDom(current);
  listeners.forEach(l => l());
}

export function usePrefs(): UiPrefs {
  return useSyncExternalStore(subscribePrefs, getPrefs);
}

export function getSeenRemoteVersions(): string[] {
  try {
    const raw = storage.get(STORAGE_KEYS.SEEN_REMOTE_VERSIONS);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.filter((v): v is string => typeof v === 'string') : [];
  } catch {
    return [];
  }
}

const UNPUSHED_KEY = 'drmDismissedUnpushedHeads';

export function getDismissedUnpushedHeads(): string[] {
  try {
    const raw = localStorage.getItem(UNPUSHED_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.filter(x => typeof x === 'string') : [];
  } catch {
    return [];
  }
}

export function markUnpushedHeadDismissed(head: string): void {
  const seen = getDismissedUnpushedHeads();
  if (!seen.includes(head)) {
    seen.push(head);
    try {
      localStorage.setItem(UNPUSHED_KEY, JSON.stringify(seen.slice(-20)));
    } catch {
      void 0;
    }
  }
}

const PR_KEY = 'drmDismissedPrs';

export function getDismissedPrs(): string[] {
  try {
    const raw = localStorage.getItem(PR_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.filter(x => typeof x === 'string') : [];
  } catch {
    return [];
  }
}

export function markPrDismissed(number: number): void {
  const key = '#' + number;
  const seen = getDismissedPrs();
  if (!seen.includes(key)) {
    seen.push(key);
    try {
      localStorage.setItem(PR_KEY, JSON.stringify(seen.slice(-20)));
    } catch {
      void 0;
    }
  }
}

export function markRemoteVersionSeen(version: string): void {
  const seen = getSeenRemoteVersions();
  if (!seen.includes(version)) {
    seen.push(version);
    storage.set(STORAGE_KEYS.SEEN_REMOTE_VERSIONS, JSON.stringify(seen.slice(-50)));
  }
}

const SKIPPED_VERSIONS_KEY = 'drmSkippedRemoteVersions';

export function getSkippedVersions(): string[] {
  try {
    const raw = localStorage.getItem(SKIPPED_VERSIONS_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.filter((v): v is string => typeof v === 'string') : [];
  } catch {
    return [];
  }
}

export function skipRemoteVersion(version: string): void {
  const skipped = getSkippedVersions();
  if (!skipped.includes(version)) {
    skipped.push(version);
    try {
      localStorage.setItem(SKIPPED_VERSIONS_KEY, JSON.stringify(skipped.slice(-20)));
    } catch {
      void 0;
    }
  }
}

export function unskipRemoteVersion(version: string): void {
  const skipped = getSkippedVersions().filter(v => v !== version);
  try {
    localStorage.setItem(SKIPPED_VERSIONS_KEY, JSON.stringify(skipped));
  } catch {
    void 0;
  }
}

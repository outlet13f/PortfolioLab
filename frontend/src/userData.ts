import { api } from './api';
import type {
  HoldingItem,
  PortfolioImportMode,
  PortfolioImportResponse,
  PortfolioRecord,
} from './types';

/**
 * Saved portfolios and holdings.
 *
 * A dashboard running on the user's own PC keeps them in its local database. A deployed server has no
 * accounts, so there they stay in this browser and are only sent along for a calculation.
 */

export type StorageMode = 'server' | 'browser';

const PORTFOLIOS_KEY = 'portfoliolab.saved_portfolios.v1';
const HOLDINGS_KEY = 'portfoliolab.holdings.v1';

let modePromise: Promise<StorageMode> | null = null;

function storageMode(): Promise<StorageMode> {
  if (!modePromise) {
    modePromise = api.getStorageMode().catch((err) => {
      modePromise = null; // e.g. the server was waking up: ask again next time
      throw err;
    });
  }
  return modePromise;
}

function readList<T>(key: string): T[] {
  const raw = window.localStorage.getItem(key);
  if (raw === null) return [];
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    parsed = null;
  }
  // Refuse rather than return an empty list, which the next save would write over the user's data
  if (!Array.isArray(parsed)) throw new Error('이 브라우저에 저장된 데이터를 읽을 수 없습니다.');
  return parsed as T[];
}

function writeList<T>(key: string, items: T[]): void {
  try {
    window.localStorage.setItem(key, JSON.stringify(items));
  } catch {
    throw new Error('이 브라우저에 저장하지 못했습니다. 저장 공간이나 개인정보 보호(시크릿) 설정을 확인해 주세요.');
  }
}

function newestFirst(items: PortfolioRecord[]): PortfolioRecord[] {
  return [...items].sort(
    (a, b) => (b.updated_at ?? '').localeCompare(a.updated_at ?? '') || (b.id ?? 0) - (a.id ?? 0),
  );
}

/** Never reuses the ID of a deleted portfolio that may still be open in the editor. */
function nextId(items: PortfolioRecord[]): number {
  return Math.max(Date.now(), ...items.map((p) => (p.id ?? 0) + 1));
}

function mergeImported(
  current: PortfolioRecord[],
  incoming: PortfolioRecord[],
  mode: PortfolioImportMode,
): PortfolioImportResponse {
  const now = new Date().toISOString();
  const items = mode === 'replace' ? [] : [...current];
  let added = 0;
  let updated = 0;
  for (const rec of incoming) {
    const name = rec.name.trim();
    const at = mode === 'merge' ? items.findIndex((p) => p.name.trim() === name) : -1;
    if (at >= 0) {
      items[at] = { ...rec, name, id: items[at].id, created_at: items[at].created_at, updated_at: now };
      updated += 1;
    } else {
      items.push({ ...rec, name, id: nextId([...current, ...items]), created_at: now, updated_at: now });
      added += 1;
    }
  }
  return { added_count: added, updated_count: updated, total_count: items.length, portfolios: newestFirst(items) };
}

export const userData = {
  mode: storageMode,

  listPortfolios: async (): Promise<PortfolioRecord[]> =>
    (await storageMode()) === 'server' ? api.listPortfolios() : newestFirst(readList<PortfolioRecord>(PORTFOLIOS_KEY)),

  savePortfolio: async (record: PortfolioRecord): Promise<PortfolioRecord> => {
    if ((await storageMode()) === 'server') return api.savePortfolio(record);
    const items = readList<PortfolioRecord>(PORTFOLIOS_KEY);
    const now = new Date().toISOString();
    const at = record.id ? items.findIndex((p) => p.id === record.id) : -1;
    const saved: PortfolioRecord = {
      ...record,
      id: at >= 0 ? items[at].id : nextId(items),
      created_at: at >= 0 ? items[at].created_at : now,
      updated_at: now,
    };
    if (at >= 0) items[at] = saved;
    else items.push(saved);
    writeList(PORTFOLIOS_KEY, items);
    return saved;
  },

  deletePortfolio: async (id: number): Promise<void> => {
    if ((await storageMode()) === 'server') {
      await api.deletePortfolio(id);
      return;
    }
    writeList(PORTFOLIOS_KEY, readList<PortfolioRecord>(PORTFOLIOS_KEY).filter((p) => p.id !== id));
  },

  importPortfolios: async (rawJson: string, mode: PortfolioImportMode): Promise<PortfolioImportResponse> => {
    if ((await storageMode()) === 'server') return api.importPortfolios({ raw_json: rawJson, mode });
    const incoming = await api.parsePortfolios(rawJson);
    const res = mergeImported(readList<PortfolioRecord>(PORTFOLIOS_KEY), incoming, mode);
    writeList(PORTFOLIOS_KEY, res.portfolios);
    return res;
  },

  getHoldings: async (): Promise<HoldingItem[]> => {
    if ((await storageMode()) === 'server') return api.getHoldings();
    const items = readList<HoldingItem>(HOLDINGS_KEY);
    if (items.length === 0) return items;
    return api.priceHoldings(items).catch(() => items); // still show them when prices are unavailable
  },

  saveHoldings: async (items: HoldingItem[]): Promise<HoldingItem[]> => {
    if ((await storageMode()) === 'server') return api.saveHoldings(items);
    const priced = await api.priceHoldings(items);
    writeList(HOLDINGS_KEY, priced);
    return priced;
  },

  uploadHoldingsCsv: async (file: File): Promise<HoldingItem[]> => {
    const onServer = (await storageMode()) === 'server';
    const parsed = await api.uploadHoldingsCsv(file, onServer);
    if (!onServer) writeList(HOLDINGS_KEY, parsed);
    return parsed;
  },
};

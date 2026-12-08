import { type Transactions, useApi } from './api';

// Past the trade deadline every Trade button is greyed out and can't be tapped (Tommy, 2026-12-03), so the
// trade page is never reachable; its "Trades are closed" screen stays only as a safety net. Read from the same
// /transactions call the tab bar already makes; older servers send no flag, so they count as open.
export function useTradesOpen(): boolean {
  const { data } = useApi<Transactions>('/transactions');
  return data?.trades_open !== false;
}

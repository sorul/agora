// Values of the history filter form; `EMPTY_HISTORY_FILTERS` is the
// unfiltered history, newest first.

import type { DebateStatus, HistorySort, SortOrder } from '../api/types.ts'

export interface HistoryFilterValues {
  q: string
  partyIds: string[]
  // `''`: any status.
  status: DebateStatus | ''
  createdFrom: string
  createdTo: string
  sort: HistorySort
  order: SortOrder
}

export const EMPTY_HISTORY_FILTERS: HistoryFilterValues = {
  q: '',
  partyIds: [],
  status: '',
  createdFrom: '',
  createdTo: '',
  sort: 'created_at',
  order: 'desc',
}

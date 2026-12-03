import { router, useLocalSearchParams } from 'expo-router';

import { BidForm } from '../../components/market/WaiverSheets';
import { Back, Screen } from '../../components/ui';

export { ScreenError as ErrorBoundary } from '../../components/ScreenState';

// Bid on a free agent from the player page or Transactions: the same form as the Market's bid sheet (option A,
// Tommy 2026-12-03), full screen. Bids come out of cap space left; a full roster picks who to drop.
export default function BidPage() {
  const { id, name, pos, team } = useLocalSearchParams<{ id: string; name?: string; pos?: string; team?: string }>();
  return (
    <Screen>
      <Back label="Back" />
      <BidForm player={{ player_id: id, name: name ?? 'this player', pos: pos ?? '', nfl_team: team ?? 'FA' }}
        onDone={() => router.replace('/transactions')} />
    </Screen>
  );
}

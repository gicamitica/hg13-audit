# PumpBurst

PumpBurst is a Solana migration-sniper PAPER engine rebuilt from the supplied transcript.

## Default strategy: TRANSCRIPT_MIGRATION

1. Listen for Pump.fun -> PumpSwap migration and Meteora DBC graduation/migration.
2. Do **not** buy a token merely because it was created on a bonding curve.
3. Before BUY, apply the transcript filters:
   - partial scam-keyword blacklist;
   - exact-name blacklist;
   - minimum name length;
   - duplicate token-name rejection for the current session;
   - optional ASCII-only names (off by default);
   - creator/developer wallet launch history;
   - reject developer wallets with more than 5 recent token creations;
   - reject stale migration events.
4. AUTO BUY starts OFF (dashboard `PAUSED`).
5. Transcript trade settings are the defaults:
   - 0.05 SOL per BUY;
   - 15% slippage **tolerance**;
   - 0.00005 SOL priority fee;
   - 5 second cooldown between BUYs.
6. Intended live routes:
   - Pump.fun/PumpSwap: PumpPortal;
   - Meteora: Jupiter.
7. PAPER positions are re-quoted every 5 seconds.
8. Exit is manual `SELL 100%` from the dashboard, matching the transcript. The migration runtime deliberately does not use the old automatic -10% hard stop/trailing engine.

## Safety / isolation

- `LIVE` execution is intentionally disabled while the PAPER path is being validated.
- Secrets belong only in the server `.env`; no API keys or wallet secrets are committed.
- Migration PAPER uses a separate ledger: `data/pumpburst-migration.sqlite3`.
- The previous launch-burst runtime remains available only as `LEGACY_BURST` for comparison/tests.
- Internal timestamps are UTC; UI/reporting timezone is `Europe/Bucharest`.

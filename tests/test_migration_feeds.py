from pumpburst.config import settings
from pumpburst.migration_feeds import (
    MeteoraMigrationFeed,
    PumpPortalMigrationFeed,
    extract_meteora_mint,
)


def test_meteora_migration_marker():
    assert MeteoraMigrationFeed.looks_like_migration(
        ["Program log: Instruction: MigrationDammV2"]
    )
    assert not MeteoraMigrationFeed.looks_like_migration(
        ["Program log: Instruction: Swap"]
    )


def test_extract_migrated_mint_ignores_quote_and_new_lp():
    base = "BaseMint1111111111111111111111111111111111"
    lp = "LpMint222222222222222222222222222222222222"
    tx = {
        "meta": {
            "preTokenBalances": [
                {"mint": base},
                {"mint": settings.wrapped_sol_mint},
            ],
            "postTokenBalances": [
                {"mint": base},
                {"mint": settings.wrapped_sol_mint},
                {"mint": lp},
            ],
        }
    }
    assert extract_meteora_mint(tx) == base


def test_pumpportal_creation_cache_enriches_later_migration():
    async def noop_event(_event):
        return None

    def noop_status(_source, _status, _error):
        return None

    feed = PumpPortalMigrationFeed(noop_event, noop_status)
    mint = "Mint111111111111111111111111111111111111111"
    creator = "Creator1111111111111111111111111111111111111"

    creation = {
        "txType": "create",
        "mint": mint,
        "name": "Migration Cat",
        "symbol": "MCAT",
        "traderPublicKey": creator,
        "signature": "create-signature",
    }
    assert feed.is_creation_message(creation)
    feed.remember_creation(creation)

    event = feed.migration_event(
        {
            "txType": "migrate",
            "mint": mint,
            "signature": "migration-signature",
            "timestamp": 1_700_000_000,
        }
    )
    assert event is not None
    assert event.name == "Migration Cat"
    assert event.symbol == "MCAT"
    assert event.creator == creator
    assert event.signature == "migration-signature"


def test_pumpportal_creation_is_not_a_migration_event_by_classification():
    async def noop_event(_event):
        return None

    def noop_status(_source, _status, _error):
        return None

    feed = PumpPortalMigrationFeed(noop_event, noop_status)
    assert feed.is_creation_message({"txType": "create", "mint": "abc"})
    assert not feed.is_creation_message({"txType": "migrate", "mint": "abc"})

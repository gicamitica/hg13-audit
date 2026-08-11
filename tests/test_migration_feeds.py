from pumpburst.config import settings
from pumpburst.migration_feeds import (
    MeteoraMigrationFeed,
    PumpPortalMigrationFeed,
    extract_meteora_context,
)


def test_meteora_migration_marker():
    assert MeteoraMigrationFeed.looks_like_migration(
        ["Program log: Instruction: MigrationDammV2"]
    )
    assert not MeteoraMigrationFeed.looks_like_migration(
        ["Program log: Instruction: Swap"]
    )


def test_extract_meteora_damm_v1_base_mint_from_instruction_accounts():
    virtual_pool = "VirtualPool11111111111111111111111111111111"
    base = "BaseMint1111111111111111111111111111111111"
    accounts = [f"Account{i}" for i in range(8)]
    accounts[0] = virtual_pool
    accounts[7] = base
    tx = {
        "transaction": {
            "message": {
                "instructions": [
                    {"programId": settings.meteora_dbc_program_id, "accounts": accounts}
                ]
            }
        }
    }
    context = extract_meteora_context(
        tx, ["Program log: Instruction: MigrateMeteoraDamm"]
    )
    assert context is not None
    assert context.virtual_pool == virtual_pool
    assert context.mint == base


def test_extract_meteora_damm_v2_base_mint_from_instruction_accounts():
    virtual_pool = "VirtualPool11111111111111111111111111111111"
    base = "BaseMint2222222222222222222222222222222222"
    accounts = [f"Account{i}" for i in range(14)]
    accounts[0] = virtual_pool
    accounts[13] = base
    tx = {
        "transaction": {
            "message": {
                "instructions": [
                    {"programId": settings.meteora_dbc_program_id, "accounts": accounts}
                ]
            }
        }
    }
    context = extract_meteora_context(
        tx, ["Program log: Instruction: MigrationDammV2"]
    )
    assert context is not None
    assert context.virtual_pool == virtual_pool
    assert context.mint == base


def test_meteora_pool_identity_offsets_follow_official_pool_state_layout():
    assert MeteoraMigrationFeed.POOL_CREATOR_OFFSET == 104
    assert MeteoraMigrationFeed.POOL_BASE_MINT_OFFSET == 136
    assert MeteoraMigrationFeed.POOL_IDENTITY_END == 168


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

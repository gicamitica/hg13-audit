from pumpburst.config import settings
from pumpburst.migration_feeds import MeteoraMigrationFeed, extract_meteora_mint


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

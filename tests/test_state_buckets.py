from datetime import datetime, timezone

from pumpburst.models import Decision, LaunchView
from pumpburst.state import RuntimeState


def _launch(decision: Decision) -> LaunchView:
    now = datetime.now(timezone.utc)
    return LaunchView(
        mint="mint-demo",
        symbol="DEMO",
        name="Demo",
        launch_utc=now,
        launch_local=now,
        decision=decision,
        reason=decision.value,
    )


def test_selected_bucket_does_not_keep_stale_decision():
    state = RuntimeState()
    launch = _launch(Decision.SELECT)
    state.upsert_launch(launch)
    assert [item.mint for item in state.selected] == ["mint-demo"]

    launch.decision = Decision.WATCH
    launch.reason = "weakened"
    state.upsert_launch(launch)
    assert list(state.selected) == []

    launch.decision = Decision.REJECT
    launch.reason = "failed"
    state.upsert_launch(launch)
    assert list(state.selected) == []
    assert [item.mint for item in state.rejected] == ["mint-demo"]

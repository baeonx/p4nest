from p4nest.kernel.errors import InvalidStateTransition
from p4nest.kernel.state import ExperimentState, StateMachine, run_status


def test_new_cannot_skip_to_built():
    machine = StateMachine()

    try:
        machine.advance(ExperimentState.BUILT)
    except InvalidStateTransition as exc:
        assert exc.current is ExperimentState.NEW
        assert exc.requested is ExperimentState.BUILT
    else:  # pragma: no cover - the assertion below reports the failure
        raise AssertionError("transition should have been rejected")


def test_full_success_path_transitions_in_order():
    machine = StateMachine()
    path = [
        ExperimentState.PLANNED,
        ExperimentState.BUILT,
        ExperimentState.STARTED,
        ExperimentState.READY,
        ExperimentState.CONNECTED,
        ExperimentState.INSTALLED,
        ExperimentState.FLOWS_APPLIED,
        ExperimentState.SERVING,
        ExperimentState.STOPPING,
        ExperimentState.STOPPED,
    ]

    for target in path:
        assert machine.can(target) is True
        machine.advance(target)

    assert machine.state is ExperimentState.STOPPED


def test_failed_cleanup_only_allows_stopping():
    machine = StateMachine(ExperimentState.FAILED)

    assert machine.can(ExperimentState.STOPPING) is True
    assert machine.can(ExperimentState.PLANNED) is False


def test_stopped_is_terminal():
    machine = StateMachine(ExperimentState.STOPPED)

    assert machine.can(ExperimentState.NEW) is False


def test_every_state_has_a_run_status():
    for state in ExperimentState:
        assert run_status(state) in {"planned", "built", "starting", "started", "stopped", "error"}


def test_state_to_run_status_mapping_is_stable():
    assert run_status(ExperimentState.BUILT) == "built"
    assert run_status(ExperimentState.STARTED) == "starting"
    assert run_status(ExperimentState.SERVING) == "started"
    assert run_status(ExperimentState.FAILED) == "error"

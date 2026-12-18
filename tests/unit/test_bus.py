import logging

from dog_trainer.bus import EventBus
from dog_trainer.events import ActionFailed, ActionSucceeded


def make_event(name: str = "action") -> ActionSucceeded:
    return ActionSucceeded(action=name, timestamp=1.0)


def test_delivers_only_to_matching_event_type() -> None:
    bus = EventBus()
    succeeded: list[ActionSucceeded] = []
    failed: list[ActionFailed] = []

    bus.subscribe(ActionSucceeded, succeeded.append)
    bus.subscribe(ActionFailed, failed.append)

    event = make_event("set default volume")
    bus.publish(event)

    assert succeeded == [event]
    assert failed == []


def test_calls_all_subscribers_in_registration_order() -> None:
    bus = EventBus()
    calls: list[str] = []

    bus.subscribe(ActionSucceeded, lambda _event: calls.append("first"))
    bus.subscribe(ActionSucceeded, lambda _event: calls.append("second"))
    bus.subscribe(ActionSucceeded, lambda _event: calls.append("third"))

    bus.publish(make_event())

    assert calls == ["first", "second", "third"]


def test_unsubscribe_stops_delivery_and_is_idempotent() -> None:
    bus = EventBus()
    events: list[ActionSucceeded] = []
    unsubscribe = bus.subscribe(ActionSucceeded, events.append)
    other_events: list[ActionSucceeded] = []
    bus.subscribe(ActionSucceeded, other_events.append)

    assert unsubscribe is not None
    bus.publish(make_event("one"))
    unsubscribe()
    unsubscribe()
    bus.publish(make_event("two"))

    assert [event.action for event in events] == ["one"]
    assert [event.action for event in other_events] == ["one", "two"]


def test_duplicate_subscription_requires_matching_unsubscribes() -> None:
    bus = EventBus()
    events: list[str] = []

    def handler(event: ActionSucceeded) -> None:
        events.append(event.action)

    unsubscribe_first = bus.subscribe(ActionSucceeded, handler)
    bus.subscribe(ActionSucceeded, handler)

    bus.publish(make_event("one"))
    unsubscribe_first()
    bus.publish(make_event("two"))

    assert events == ["one", "one", "two"]


def test_subscriber_exception_is_logged_and_isolated(caplog) -> None:
    bus = EventBus()
    calls: list[str] = []

    def broken(_event: ActionSucceeded) -> None:
        calls.append("broken")
        raise RuntimeError("subscriber exploded")

    bus.subscribe(ActionSucceeded, broken)
    bus.subscribe(ActionSucceeded, lambda _event: calls.append("healthy"))

    with caplog.at_level(logging.ERROR, logger="dog_trainer.bus"):
        bus.publish(make_event())

    assert calls == ["broken", "healthy"]
    assert "subscriber exploded" in caplog.text
    assert "ActionSucceeded" in caplog.text


def test_mutations_during_publish_apply_to_the_next_publish() -> None:
    bus = EventBus()
    calls: list[str] = []

    def late(event: ActionSucceeded) -> None:
        calls.append(f"late:{event.action}")

    unsubscribe_second = None

    def second(event: ActionSucceeded) -> None:
        calls.append(f"second:{event.action}")

    def first(event: ActionSucceeded) -> None:
        calls.append(f"first:{event.action}")
        bus.subscribe(ActionSucceeded, late)
        assert unsubscribe_second is not None
        unsubscribe_second()

    bus.subscribe(ActionSucceeded, first)
    unsubscribe_second = bus.subscribe(ActionSucceeded, second)

    bus.publish(make_event("one"))
    assert calls == ["first:one", "second:one"]

    calls.clear()
    bus.publish(make_event("two"))
    assert calls == ["first:two", "late:two"]


def test_nested_publish_is_delivered_before_outer_publish_continues() -> None:
    bus = EventBus()
    calls: list[str] = []

    def on_success(event: ActionSucceeded) -> None:
        calls.append(f"success:{event.action}")
        if event.action == "outer":
            bus.publish(ActionFailed(action="inner", error="detail", timestamp=2.0))

    def on_failure(event: ActionFailed) -> None:
        calls.append(f"failure:{event.action}")

    bus.subscribe(ActionSucceeded, on_success)
    bus.subscribe(ActionFailed, on_failure)
    bus.subscribe(ActionSucceeded, lambda event: calls.append(f"second:{event.action}"))

    bus.publish(make_event("outer"))

    assert calls == ["success:outer", "failure:inner", "second:outer"]

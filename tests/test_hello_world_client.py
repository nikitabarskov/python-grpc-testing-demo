import queue
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import cast

import grpc
import grpc_testing
import pytest

from nikitabarskov.helloworld.v1beta1 import hello_world_pb2
from nikitabarskov.sdk.client import HelloWorldClient

SERVICE = hello_world_pb2.DESCRIPTOR.services_by_name["GreeterService"]
SAY_HELLO = SERVICE.methods_by_name["SayHello"]
TIMEOUT_SECONDS = 5
NO_METADATA = ()
NO_DETAILS = ""

# A server script plays the server side of one SayHello call.
# It returns the names it received, so the test can check what the client sent.
ServerScript = Callable[[grpc_testing.StreamStreamChannelRpc], list[str]]


@dataclass(frozen=True)
class Outcome:
    messages: list[str]
    code: grpc.StatusCode = grpc.StatusCode.OK
    details: str | None = NO_DETAILS


def greeting(name: str) -> hello_world_pb2.SayHelloResponse:
    return hello_world_pb2.SayHelloResponse(message=f"Hello, {name}!")


def take_names(rpc: grpc_testing.StreamStreamChannelRpc, count: int) -> list[str]:
    return [rpc.take_request().name for _ in range(count)]


def finish_ok(rpc: grpc_testing.StreamStreamChannelRpc) -> None:
    rpc.requests_closed()
    rpc.terminate(NO_METADATA, grpc.StatusCode.OK, NO_DETAILS)


def collect(client: HelloWorldClient, names: list[str]) -> Outcome:
    """Run the client and keep the messages it yielded before any error."""
    messages: list[str] = []
    try:
        # A loop, not list(): keep the messages read before an error.
        for message in client.say_hello(names):
            messages.append(message)  # noqa: PERF402
    except grpc.RpcError as error:
        return Outcome(messages, error.code(), error.details())
    return Outcome(messages)


# --- Server scripts -----------------------------------------------------------


def greet_each(count: int) -> ServerScript:
    """Answer each request at once: the usual ping-pong."""

    def script(rpc: grpc_testing.StreamStreamChannelRpc) -> list[str]:
        received: list[str] = []
        for _ in range(count):
            name = rpc.take_request().name
            received.append(name)
            rpc.send_response(greeting(name))
        finish_ok(rpc)
        return received

    return script


def close_without_requests(rpc: grpc_testing.StreamStreamChannelRpc) -> list[str]:
    finish_ok(rpc)
    return []


def greet_all_at_end(rpc: grpc_testing.StreamStreamChannelRpc) -> list[str]:
    """Read the whole request stream first, then answer: no interleaving."""
    received = take_names(rpc, 2)
    rpc.requests_closed()
    for name in received:
        rpc.send_response(greeting(name))
    rpc.terminate(NO_METADATA, grpc.StatusCode.OK, NO_DETAILS)
    return received


def greet_twice_each(rpc: grpc_testing.StreamStreamChannelRpc) -> list[str]:
    """More responses than requests."""
    name = rpc.take_request().name
    rpc.send_response(greeting(name))
    rpc.send_response(greeting(name))
    finish_ok(rpc)
    return [name]


def greet_once_for_all(rpc: grpc_testing.StreamStreamChannelRpc) -> list[str]:
    """Fewer responses than requests: one aggregated response."""
    received = take_names(rpc, 3)
    rpc.send_response(greeting(" and ".join(received)))
    finish_ok(rpc)
    return received


def greet_before_request(rpc: grpc_testing.StreamStreamChannelRpc) -> list[str]:
    """The server speaks first, before it reads any request."""
    rpc.send_response(greeting("stranger"))
    received = take_names(rpc, 1)
    rpc.send_response(greeting(received[0]))
    finish_ok(rpc)
    return received


def fail_at_once(code: grpc.StatusCode, details: str) -> ServerScript:
    def script(rpc: grpc_testing.StreamStreamChannelRpc) -> list[str]:
        rpc.terminate(NO_METADATA, code, details)
        return []

    return script


# --- Table-driven test --------------------------------------------------------


@dataclass(frozen=True)
class SayHelloTestScenario:
    name: str
    names: list[str]
    server: ServerScript
    expected_requests: list[str]
    expected: Outcome = field(default_factory=lambda: Outcome([]))


SAY_HELLO_TEST_SCENARIOS: list[SayHelloTestScenario] = [
    SayHelloTestScenario(
        name="ping-pong",
        names=["Nikita", "Michael"],
        server=greet_each(2),
        expected_requests=["Nikita", "Michael"],
        expected=Outcome(["Hello, Nikita!", "Hello, Michael!"]),
    ),
    SayHelloTestScenario(
        name="single-name",
        names=["Nikita"],
        server=greet_each(1),
        expected_requests=["Nikita"],
        expected=Outcome(["Hello, Nikita!"]),
    ),
    SayHelloTestScenario(
        name="no-names",
        names=[],
        server=close_without_requests,
        expected_requests=[],
        expected=Outcome([]),
    ),
    SayHelloTestScenario(
        name="unicode-name",
        names=["Никита"],
        server=greet_each(1),
        expected_requests=["Никита"],
        expected=Outcome(["Hello, Никита!"]),
    ),
    SayHelloTestScenario(
        name="server-answers-after-all-requests",
        names=["Nikita", "Michael"],
        server=greet_all_at_end,
        expected_requests=["Nikita", "Michael"],
        expected=Outcome(["Hello, Nikita!", "Hello, Michael!"]),
    ),
    SayHelloTestScenario(
        name="more-responses-than-requests",
        names=["Nikita"],
        server=greet_twice_each,
        expected_requests=["Nikita"],
        expected=Outcome(["Hello, Nikita!", "Hello, Nikita!"]),
    ),
    SayHelloTestScenario(
        name="fewer-responses-than-requests",
        names=["Nikita", "Michael", "Anna"],
        server=greet_once_for_all,
        expected_requests=["Nikita", "Michael", "Anna"],
        expected=Outcome(["Hello, Nikita and Michael and Anna!"]),
    ),
    SayHelloTestScenario(
        name="server-speaks-first",
        names=["Nikita"],
        server=greet_before_request,
        expected_requests=["Nikita"],
        expected=Outcome(["Hello, stranger!", "Hello, Nikita!"]),
    ),
    SayHelloTestScenario(
        name="unavailable-before-any-request",
        names=["Nikita"],
        server=fail_at_once(grpc.StatusCode.UNAVAILABLE, "server is down"),
        expected_requests=[],
        expected=Outcome([], grpc.StatusCode.UNAVAILABLE, "server is down"),
    ),
    SayHelloTestScenario(
        name="deadline-exceeded",
        names=["Nikita"],
        server=fail_at_once(grpc.StatusCode.DEADLINE_EXCEEDED, "too slow"),
        expected_requests=[],
        expected=Outcome([], grpc.StatusCode.DEADLINE_EXCEEDED, "too slow"),
    ),
]


@pytest.fixture
def channel() -> grpc_testing.Channel:
    # grpc_testing has no type hints, so name the type it returns.
    return cast(
        "grpc_testing.Channel",
        grpc_testing.channel([SERVICE], grpc_testing.strict_real_time()),
    )


@pytest.fixture
def executor() -> Iterator[ThreadPoolExecutor]:
    # The client blocks on the channel, so it MUST run in another thread
    # while the test thread plays the server.
    with ThreadPoolExecutor(max_workers=1) as pool:
        yield pool


@pytest.mark.parametrize(
    "scenario", SAY_HELLO_TEST_SCENARIOS, ids=lambda scenario: scenario.name
)
def test_say_hello(
    scenario: SayHelloTestScenario,
    channel: grpc_testing.Channel,
    executor: ThreadPoolExecutor,
) -> None:
    client = HelloWorldClient(channel)
    future = executor.submit(collect, client, scenario.names)

    _, rpc = channel.take_stream_stream(SAY_HELLO)
    received = scenario.server(rpc)

    assert received == scenario.expected_requests
    assert future.result(timeout=TIMEOUT_SECONDS) == scenario.expected


# --- Tests that do not fit the table ------------------------------------------
# These check *when* things happen, not only *what* comes out,
# so each needs its own steps between the client and the server.


def test_say_hello_yields_each_response_before_the_stream_ends(
    channel: grpc_testing.Channel, executor: ThreadPoolExecutor
) -> None:
    client = HelloWorldClient(channel)
    yielded: queue.Queue[str] = queue.Queue()
    future = executor.submit(
        lambda: [yielded.put(message) for message in client.say_hello(["A", "B"])]
    )

    _, rpc = channel.take_stream_stream(SAY_HELLO)
    rpc.take_request()
    rpc.send_response(greeting("A"))
    # The stream is still open, but the client already has the first message.
    assert yielded.get(timeout=TIMEOUT_SECONDS) == "Hello, A!"

    rpc.take_request()
    rpc.send_response(greeting("B"))
    assert yielded.get(timeout=TIMEOUT_SECONDS) == "Hello, B!"

    finish_ok(rpc)
    future.result(timeout=TIMEOUT_SECONDS)


def test_say_hello_reads_names_lazily(
    channel: grpc_testing.Channel, executor: ThreadPoolExecutor
) -> None:
    client = HelloWorldClient(channel)
    names: queue.Queue[str | None] = queue.Queue()

    def names_from_queue() -> Iterator[str]:
        while (name := names.get(timeout=TIMEOUT_SECONDS)) is not None:
            yield name

    future = executor.submit(lambda: list(client.say_hello(names_from_queue())))

    _, rpc = channel.take_stream_stream(SAY_HELLO)
    # The client sends a request only when its input produces a name,
    # so a caller can choose the next name after it sees the last reply.
    names.put("Nikita")
    assert rpc.take_request().name == "Nikita"
    rpc.send_response(greeting("Nikita"))

    names.put("Michael")
    assert rpc.take_request().name == "Michael"
    rpc.send_response(greeting("Michael"))

    names.put(None)
    finish_ok(rpc)
    assert future.result(timeout=TIMEOUT_SECONDS) == [
        "Hello, Nikita!",
        "Hello, Michael!",
    ]


# --- Failures after a response ------------------------------------------------
# grpc_testing quirk: once rpc.terminate() sets an error code, the fake channel
# returns the error at once and drops responses the client has not read yet.
# Real gRPC delivers them first. So the test MUST wait until the client has
# read a response before it fails the call.


def collect_reporting(
    client: HelloWorldClient, names: list[str], yielded: queue.Queue[str]
) -> Outcome:
    """Like collect(), but put each message on a queue as soon as it arrives."""
    messages: list[str] = []
    try:
        for message in client.say_hello(names):
            messages.append(message)
            yielded.put(message)
    except grpc.RpcError as error:
        return Outcome(messages, error.code(), error.details())
    return Outcome(messages)


def test_say_hello_keeps_messages_received_before_a_failure(
    channel: grpc_testing.Channel, executor: ThreadPoolExecutor
) -> None:
    client = HelloWorldClient(channel)
    yielded: queue.Queue[str] = queue.Queue()
    future = executor.submit(collect_reporting, client, ["Nikita", "Michael"], yielded)

    _, rpc = channel.take_stream_stream(SAY_HELLO)
    rpc.take_request()
    rpc.send_response(greeting("Nikita"))
    assert yielded.get(timeout=TIMEOUT_SECONDS) == "Hello, Nikita!"
    rpc.terminate(NO_METADATA, grpc.StatusCode.INTERNAL, "crashed")

    assert future.result(timeout=TIMEOUT_SECONDS) == Outcome(
        ["Hello, Nikita!"], grpc.StatusCode.INTERNAL, "crashed"
    )


def test_say_hello_stops_when_server_rejects_a_name(
    channel: grpc_testing.Channel, executor: ThreadPoolExecutor
) -> None:
    client = HelloWorldClient(channel)
    yielded: queue.Queue[str] = queue.Queue()
    future = executor.submit(
        collect_reporting, client, ["Nikita", "", "Michael"], yielded
    )

    _, rpc = channel.take_stream_stream(SAY_HELLO)
    assert rpc.take_request().name == "Nikita"
    rpc.send_response(greeting("Nikita"))
    assert yielded.get(timeout=TIMEOUT_SECONDS) == "Hello, Nikita!"
    assert rpc.take_request().name == ""
    rpc.terminate(NO_METADATA, grpc.StatusCode.INVALID_ARGUMENT, "name is empty")

    assert future.result(timeout=TIMEOUT_SECONDS) == Outcome(
        ["Hello, Nikita!"], grpc.StatusCode.INVALID_ARGUMENT, "name is empty"
    )


def test_grpc_testing_drops_unread_responses_on_error(
    channel: grpc_testing.Channel, executor: ThreadPoolExecutor
) -> None:
    """Documents the fake channel, not the client: do not copy this pattern."""
    client = HelloWorldClient(channel)
    future = executor.submit(collect, client, ["Nikita"])

    _, rpc = channel.take_stream_stream(SAY_HELLO)
    rpc.take_request()
    rpc.send_response(greeting("Nikita"))
    rpc.terminate(NO_METADATA, grpc.StatusCode.INTERNAL, "crashed")

    outcome = future.result(timeout=TIMEOUT_SECONDS)
    assert outcome.code == grpc.StatusCode.INTERNAL
    # Real gRPC would give ["Hello, Nikita!"]. The fake gives [] or the message,
    # depending on whether the client thread read it before terminate().
    assert outcome.messages in ([], ["Hello, Nikita!"])

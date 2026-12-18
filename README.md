# python-grpc-testing-demo

A demo of unit tests for a bidirectional streaming gRPC client with the
`grpcio-testing` package.

## Setup

```sh
mise install      # installs buf, just and uv
just sync         # installs Python and dependencies
```

## Recipes

```sh
just generate     # regenerate gen/ from protos/
just lint         # lint protos
just check        # ruff format, ruff lint, ty
just test         # run tests
```

## How the test works

`grpc_testing.channel(...)` returns a fake channel. The test plays the server:

1. Start the client call in a worker thread. The client blocks on the channel,
   so it must not run on the test thread.
2. Call `channel.take_stream_stream(method)` to get the server side of the RPC.
3. Use `rpc.take_request()` and `rpc.send_response(...)` to exchange messages.
4. Call `rpc.requests_closed()` and `rpc.terminate(...)` to end the RPC.
5. Read the client result from the worker thread's future.

See `tests/test_hello_world_client.py`.

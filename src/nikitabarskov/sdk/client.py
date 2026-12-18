from collections.abc import Iterable, Iterator
from dataclasses import dataclass

import grpc

from nikitabarskov.helloworld.v1beta1 import hello_world_pb2, hello_world_pb2_grpc


@dataclass
class HelloWorldClient:
    channel: grpc.Channel

    def say_hello(self, messages: Iterable[str]) -> Iterator[str]:
        stub = hello_world_pb2_grpc.GreeterServiceStub(self.channel)
        for response in stub.SayHello(self._generate_requests(messages)):
            yield response.message

    @staticmethod
    def _generate_requests(
        messages: Iterable[str],
    ) -> Iterator[hello_world_pb2.SayHelloRequest]:
        for message in messages:
            yield hello_world_pb2.SayHelloRequest(name=message)

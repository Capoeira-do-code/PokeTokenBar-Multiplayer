from __future__ import annotations

import pytest

from poketokenbar.interop.http_duplex import (
    HTTPDuplexClient,
    HTTPDuplexHost,
    validate_remote_endpoint,
)


def test_http_duplex_carries_bytes_in_both_directions_on_loopback():
    host = HTTPDuplexHost()
    client = HTTPDuplexClient(host.endpoint(f"http://127.0.0.1:{host.local_port}"))
    try:
        client.sendall(b"client frame")
        assert host.connection.recv(1024) == b"client frame"

        host.connection.sendall(b"host frame")
        assert host.ready_endpoint(f"http://127.0.0.1:{host.local_port}") == client.endpoint
        assert client.recv(1024) == b"host frame"
    finally:
        client.close()
        host.close()


@pytest.mark.parametrize("endpoint", [
    "https://example.com/ptb-v1/abcdefghijklmnopqrstuvwxyz",
    "http://192.168.1.5/ptb-v1/abcdefghijklmnopqrstuvwxyz",
    "file:///etc/passwd/ptb-v1/abcdefghijklmnopqrstuvwxyz",
    "https://demo.trycloudflare.com/not-a-private-route",
    "https://demo.trycloudflare.com/ptb-v1/abcdefghijklmnopqrstuvwxyz?leak=yes",
])
def test_remote_invite_cannot_target_arbitrary_services(endpoint):
    with pytest.raises(ValueError):
        validate_remote_endpoint(endpoint)


def test_real_quick_tunnel_shape_is_accepted_without_network_access():
    endpoint = "https://random-words.trycloudflare.com/ptb-v1/abcdefghijklmnopqrstuvwxyz"
    assert validate_remote_endpoint(endpoint) == endpoint

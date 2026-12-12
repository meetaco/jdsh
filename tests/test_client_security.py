import unittest
from unittest.mock import MagicMock

from jdsh import config
from jdsh.client import JDClient
from jdsh.errors import JDConnectionError


class ClientSecurityTests(unittest.TestCase):
    def test_connect_allows_loopback_hosts_by_default(self):
        for host in ("127.0.0.1", "localhost", "::1", "[::1]"):
            with self.subTest(host=host):
                api = MagicMock()
                api.direct_connect.return_value = True
                device = object()
                api.get_device.return_value = device

                client = JDClient(config.Settings(host=host, port=3128), api=api)
                self.assertIs(client.connect(), device)
                api.direct_connect.assert_called_once_with(host, 3128)

    def test_connect_rejects_non_loopback_host_without_opt_in(self):
        for host in ("192.168.1.20", "example.org", "0.0.0.0", "10.0.0.2"):
            with self.subTest(host=host):
                api = MagicMock()
                client = JDClient(config.Settings(host=host, port=3128), api=api)
                with self.assertRaisesRegex(JDConnectionError, "allow_insecure_remote"):
                    client.connect()
                api.direct_connect.assert_not_called()

    def test_connect_allows_non_loopback_host_with_explicit_opt_in(self):
        api = MagicMock()
        api.direct_connect.return_value = True
        device = object()
        api.get_device.return_value = device

        settings = config.Settings(host="10.0.0.2", port=3128, allow_insecure_remote=True)
        client = JDClient(settings, api=api)
        self.assertIs(client.connect(), device)
        api.direct_connect.assert_called_once_with("10.0.0.2", 3128)


if __name__ == "__main__":
    unittest.main()

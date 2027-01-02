"""Which address `max serve --lan` uses, on computers with several."""

import socket
from types import SimpleNamespace

import psutil
import pytest

from max_cli.common.exceptions import ValidationError
from max_cli.interface.web.network import lan_address

LAPTOP = {
    "ProTUN": ("10.2.0.2", "255.255.255.255"),
    "vEthernet (WSL (Hyper-V firewall))": ("172.20.176.1", "255.255.240.0"),
    "Bluetooth Network": ("192.168.44.1", "255.255.255.0"),
    "Loopback": ("127.0.0.1", "255.0.0.0"),
    "Old": ("169.254.139.102", "255.255.0.0"),
    "Work": ("10.0.0.5", "255.255.255.0"),
    "Wi-Fi": ("192.168.1.101", "255.255.255.0"),
    "Internet": ("8.8.4.4", "255.255.255.0"),
}


@pytest.fixture
def adapters(monkeypatch):
    present = dict(LAPTOP)
    down: set = set()
    monkeypatch.setattr(
        psutil,
        "net_if_addrs",
        lambda: {
            name: [
                SimpleNamespace(
                    family=socket.AF_INET6, address="fe80::1", netmask=None
                ),
                SimpleNamespace(
                    family=socket.AF_INET, address=address, netmask=netmask
                ),
            ]
            for name, (address, netmask) in present.items()
        },
    )
    monkeypatch.setattr(
        psutil,
        "net_if_stats",
        lambda: {name: SimpleNamespace(isup=name not in down) for name in present},
    )
    return SimpleNamespace(present=present, down=down)


def test_the_home_network_wins(adapters):
    assert lan_address() == "192.168.1.101"


def test_an_adapter_that_is_off_is_skipped(adapters):
    adapters.down.add("Wi-Fi")
    assert lan_address() == "10.0.0.5"


def test_a_vpn_or_a_virtual_machine_is_never_picked(adapters):
    del adapters.present["Wi-Fi"], adapters.present["Work"]
    with pytest.raises(ValidationError, match="ProTUN"):
        lan_address()
    assert lan_address("10.2.0.2") == "10.2.0.2"  # unless you name it


@pytest.mark.parametrize(
    "wanted", ["0.0.0.0", "8.8.4.4", "127.0.0.1", "192.168.9.9", "x"]
)
def test_other_addresses_are_refused(adapters, wanted):
    with pytest.raises(ValidationError):
        lan_address(wanted)

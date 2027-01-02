"""Which of this computer's addresses a phone on the same network can reach."""

import re
import socket
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network

from max_cli.common.exceptions import ValidationError

# Adapters that lead to a VPN, a virtual machine or a container.
VIRTUAL_ADAPTER = re.compile(
    r"vethernet|virtual|vmware|vmnet|vbox|hyper-v|wsl|docker|^br-|^veth|virbr"
    r"|vpn|^u?tun|^tap|^wg|wireguard|tailscale|zerotier|bluetooth",
    re.IGNORECASE,
)
# A VPN's adapter often has an odd name, but its network holds one address.
ONE_ADDRESS_NETMASK = "255.255.255.255"
HOME_NETWORK = "192.168."
# Tailscale's addresses. Some providers use them too, so Max takes one only
# when --address names it.
SHARED_ADDRESSES = IPv4Network("100.64.0.0/10")


@dataclass(frozen=True)
class Adapter:
    name: str
    address: str
    netmask: str


def _adapters() -> list[Adapter]:
    """Adapters in use that have a private IPv4 address."""
    import psutil

    states = psutil.net_if_stats()
    found = []
    for name, addresses in psutil.net_if_addrs().items():
        if name not in states or not states[name].isup:
            continue
        for item in addresses:
            if item.family != socket.AF_INET:
                continue
            address = IPv4Address(item.address)
            private = address.is_private or address in SHARED_ADDRESSES
            if private and not (address.is_loopback or address.is_link_local):
                found.append(Adapter(name, item.address, item.netmask or ""))
    return found


def lan_address(wanted: str = "") -> str:
    """The address to serve on: `wanted` when this computer has it, else the
    home network's. Raises ValidationError when there's none to use."""
    adapters = _adapters()
    if wanted:
        if wanted not in {adapter.address for adapter in adapters}:
            raise ValidationError(
                f"{wanted} isn't an address of this computer on a private network."
                f" It has: {_listed(adapters)}."
            )
        return wanted
    usable = [
        adapter
        for adapter in adapters
        if adapter.netmask != ONE_ADDRESS_NETMASK
        and IPv4Address(adapter.address) not in SHARED_ADDRESSES
        and not VIRTUAL_ADAPTER.search(adapter.name)
    ]
    if not usable:
        raise ValidationError(
            "This computer isn't on a home network Max can see. Connect it to the"
            " phone's Wi-Fi, or choose an address with --address."
            f" It has: {_listed(adapters)}."
        )
    # 192.168 first: most home routers use it.
    return min(usable, key=lambda a: not a.address.startswith(HOME_NETWORK)).address


def _listed(adapters: list[Adapter]) -> str:
    return ", ".join(f"{a.address} ({a.name})" for a in adapters) or "none"

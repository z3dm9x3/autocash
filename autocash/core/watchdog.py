"""systemd integration (NFT-16) - lives in the platform layer now (TZ-11, D-PLT-1): `autocash.platform.PLT_linux`."""

from autocash.platform.PLT_linux import SystemdNotifier

__all__ = ["SystemdNotifier"]

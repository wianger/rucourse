from pathlib import Path

from ruccourse.player import Player


def test_player_is_silent_by_default(tmp_path: Path) -> None:
    ring = tmp_path / "ring.wav"
    ring.write_bytes(b"")
    player = Player(ring)
    assert player.silent is True
    player.play()
    player.stop()


def test_player_stays_silent_without_a_ring_file(tmp_path: Path) -> None:
    player = Player(tmp_path / "missing.wav", silent=False)
    assert player.silent is True
    player.play()
    player.stop()

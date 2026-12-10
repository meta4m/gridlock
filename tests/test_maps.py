"""Map preset validation and symmetry guarantees."""

from __future__ import annotations

import pytest

from gridlock.engine.maps import MAP_PRESETS, _preset


class TestPresetValidation:
    def test_unknown_terrain_char_rejected(self):
        with pytest.raises(ValueError, match="unknown terrain"):
            _preset("bad", "Bad", ["..x.", "...."], [])

    def test_ragged_rows_rejected(self):
        with pytest.raises(ValueError, match="ragged"):
            _preset("bad", "Bad", ["...", ".."], [])


class TestPresetSymmetry:
    def test_all_presets_are_rotationally_symmetric(self):
        for preset in MAP_PRESETS.values():
            flipped = [row[::-1] for row in reversed(preset.rows)]
            assert preset.rows == flipped, f"{preset.name} is not 180-degree symmetric"

    def test_ai_spawns_mirror_player_spawns(self):
        for preset in MAP_PRESETS.values():
            mirrored = preset.mirrored_ai_spawns()
            assert len(mirrored) == len(preset.player_spawns)
            for player, ai in zip(preset.player_spawns, mirrored, strict=True):
                assert ai.kind == player.kind
                assert ai.pos.r == preset.height - 1 - player.pos.r
                assert ai.pos.c == preset.width - 1 - player.pos.c

#pragma once

#include <cstdint>
#include <utility>
#include <vector>

namespace beatbot {

struct PlayerInfo {
    int id = 0;
    int x = 0;
    int y = 0;
    bool alive = true;
    double kill_share = 0.0;
};

struct BombInfo {
    int owner = 0;
    int x = 0;
    int y = 0;
    int explode_at = 0;
};

struct FlameInfo {
    int x = 0;
    int y = 0;
    int owner = -1;
    int last_lethal_turn = -1;
};

struct DynamicState {
    int turn = 0;
    std::vector<uint8_t> crates_grid;  // Flattened W * H (0: none, 1: crate '+')
    std::vector<PlayerInfo> players;
    std::vector<BombInfo> bombs;
    std::vector<FlameInfo> flames;
};

struct ActionResult {
    char move = 'S';
    int bomb = 0;

    std::pair<char, int> to_pair() const noexcept {
        return {move, bomb};
    }
};

}  // namespace beatbot

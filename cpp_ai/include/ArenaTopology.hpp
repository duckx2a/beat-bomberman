#pragma once

#include <algorithm>
#include <array>
#include <cstdint>
#include <stdexcept>
#include <string>
#include <vector>

namespace beatbot {

constexpr int CMAX = 625;      // Max board size: 25 x 25
constexpr int MAX_PLAYERS = 10;
constexpr int MAX_RANGE = 6;
constexpr int HMAX = 12;
constexpr int INF = 10000;

constexpr char DIR_CHARS[5] = {'U', 'D', 'L', 'R', 'S'};
constexpr int DX[5] = {0, 0, -1, 1, 0};
constexpr int DY[5] = {-1, 1, 0, 0, 0};

/**
 * Immutable Flyweight holding static arena geometry, precomputed neighbor/ray tables,
 * and deterministic shrink collapse schedule. Shared across all CppBotAgents in a match
 * via std::shared_ptr<const ArenaTopology>.
 */
class ArenaTopology {
public:
    int width = 0;
    int height = 0;
    int cells = 0;
    int player_count = 0;
    int max_turns = 300;
    int bomb_fuse = 4;
    int bomb_range = 3;
    int bomb_capacity = 2;
    int flame_duration = 2;
    int first_shrink_turn = 150;
    int shrink_interval = 20;
    int extinction_turn = 300;

    std::array<uint8_t, CMAX> permanent_wall{};
    std::array<int, CMAX> edge_dist{};
    std::array<int, CMAX> collapse_turn{};
    std::array<std::array<int, 5>, CMAX> neighbor{};
    // Precomputed cardinal rays stopped early at static permanent walls (-1 terminates ray)
    std::array<std::array<std::array<int, MAX_RANGE>, 4>, CMAX> ray{};

    ArenaTopology(
        int width_,
        int height_,
        int player_count_,
        int max_turns_,
        int bomb_fuse_,
        int bomb_range_,
        int bomb_capacity_,
        int flame_duration_,
        int first_shrink_turn_,
        int shrink_interval_,
        const std::vector<std::string>& permanent_wall_rows = {}
    )
        : width(width_),
          height(height_),
          cells(width_ * height_),
          player_count(player_count_),
          max_turns(max_turns_),
          bomb_fuse(bomb_fuse_),
          bomb_range(std::min(bomb_range_, MAX_RANGE)),
          bomb_capacity(bomb_capacity_),
          flame_duration(flame_duration_),
          first_shrink_turn(first_shrink_turn_),
          shrink_interval(std::max(1, shrink_interval_)) {
        if (width <= 0 || height <= 0 || cells > CMAX) {
            throw std::invalid_argument("Board dimensions exceed CMAX (25x25)");
        }
        if (player_count < 2 || player_count > MAX_PLAYERS) {
            throw std::invalid_argument("player_count must be in [2, 10]");
        }

        const bool has_rows = static_cast<int>(permanent_wall_rows.size()) == height;
        int max_collapse = 0;

        for (int y = 0; y < height; ++y) {
            for (int x = 0; x < width; ++x) {
                const int c = y * width + x;
                const int e = std::min({x, y, width - 1 - x, height - 1 - y});
                edge_dist[c] = e;

                bool is_wall = false;
                if (has_rows && x < static_cast<int>(permanent_wall_rows[y].size())) {
                    is_wall = (permanent_wall_rows[y][x] == '#');
                } else {
                    is_wall = (e == 0) || ((x % 2 == 0) && (y % 2 == 0));
                }
                permanent_wall[c] = is_wall ? 1 : 0;

                if (is_wall || e == 0) {
                    collapse_turn[c] = 0;
                } else {
                    collapse_turn[c] = first_shrink_turn + (e - 1) * shrink_interval;
                    max_collapse = std::max(max_collapse, collapse_turn[c]);
                }

                neighbor[c][0] = (y > 0) ? (c - width) : -1;
                neighbor[c][1] = (y + 1 < height) ? (c + width) : -1;
                neighbor[c][2] = (x > 0) ? (c - 1) : -1;
                neighbor[c][3] = (x + 1 < width) ? (c + 1) : -1;
                neighbor[c][4] = c;
            }
        }

        extinction_turn = std::min(max_turns, max_collapse > 0 ? max_collapse : max_turns);

        // Precompute blast rays stopping at static permanent walls
        for (int c = 0; c < cells; ++c) {
            for (int d = 0; d < 4; ++d) {
                int z = c;
                bool blocked = false;
                for (int r = 0; r < MAX_RANGE; ++r) {
                    if (!blocked && r < bomb_range) {
                        z = neighbor[z][d];
                        if (z < 0 || permanent_wall[z]) {
                            blocked = true;
                            ray[c][d][r] = -1;
                        } else {
                            ray[c][d][r] = z;
                        }
                    } else {
                        ray[c][d][r] = -1;
                    }
                }
            }
        }
    }

    inline int cell_index(int x, int y) const noexcept {
        return y * width + x;
    }

    inline int cell_x(int c) const noexcept {
        return c % width;
    }

    inline int cell_y(int c) const noexcept {
        return c / width;
    }

    inline int manhattan(int a, int b) const noexcept {
        return std::abs((a % width) - (b % width)) + std::abs((a / width) - (b / width));
    }

    inline bool is_shrink_wall(int x, int y, int turn) const noexcept {
        if (x < 0 || y < 0 || x >= width || y >= height) {
            return true;
        }
        return collapse_turn[y * width + x] <= turn;
    }

    inline bool is_wall_at(int c, int turn) const noexcept {
        return collapse_turn[c] <= turn;
    }
};

}  // namespace beatbot

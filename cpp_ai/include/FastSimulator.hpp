#pragma once

#include <array>
#include <cstdint>

#include "ArenaTopology.hpp"
#include "DynamicState.hpp"

namespace beatbot {

constexpr int MAX_SIM_BOMBS = 32;

struct SimBomb {
    int owner = 0;
    int cell = 0;
    int explode_at = 0;
    int born_turn = 0;
};

struct SimBombList {
    std::array<SimBomb, MAX_SIM_BOMBS> data{};
    int count = 0;

    inline void clear() noexcept { count = 0; }
    inline void push(const SimBomb& b) noexcept {
        if (count < MAX_SIM_BOMBS) {
            data[count++] = b;
        }
    }
};

/**
 * Compact internal board representation derived once per turn from ArenaTopology + DynamicState.
 */
struct TurnContext {
    const ArenaTopology* topo = nullptr;
    int turn = 0;
    int me = 0;
    int alive_count = 0;

    std::array<uint8_t, CMAX> tile{};  // 0: floor '.', 1: crate '+', 2: wall '#'
    std::array<int, MAX_PLAYERS> player_cell{};
    std::array<uint8_t, MAX_PLAYERS> player_alive{};
    std::array<double, MAX_PLAYERS> player_kills{};

    SimBombList bombs{};
    std::array<int, CMAX> flame_expiry{};
    // Per-owner flame expiry for exact KillShare provenance
    std::array<std::array<int, CMAX>, MAX_PLAYERS> source_expiry{};
    bool has_source_owners = false;

    void build(const ArenaTopology& topology, const DynamicState& snap, int agent_id);
    bool can_place_bomb(int player_id) const noexcept;
};

/**
 * Zero-allocation time-expanded forward simulation of shrink rings, bomb chain reactions,
 * crate destruction, flame persistence, and backward survival viability DP.
 */
struct Forecast {
    int horizon = 1;
    int cells = 0;
    const ArenaTopology* topo = nullptr;

    std::array<std::array<uint8_t, CMAX>, HMAX> open{};
    std::array<std::array<uint8_t, CMAX>, HMAX> occupied{};
    std::array<std::array<uint8_t, CMAX>, HMAX> safe{};
    std::array<std::array<uint8_t, CMAX>, HMAX + 1> viable{};
    std::array<std::array<uint16_t, CMAX>, HMAX> owners{};
    std::array<int, CMAX> destroyed{};

    void simulate(
        const TurnContext& ctx,
        const SimBombList& input_bombs,
        int max_horizon = HMAX,
        bool track_provenance = false
    );

    inline int dest(int k, int c, int d) const noexcept {
        const int z = topo->neighbor[c][d];
        return (z >= 0 && open[k][z] && (!occupied[k][z] || z == c)) ? z : c;
    }

    void rebuild_viable();
};

/**
 * Simultaneous 5-first-move reachability and escape bottleneck analysis.
 */
struct ReachResult {
    std::array<int, 5> life{};
    std::array<int, 5> count{};
    std::array<int, 5> width{};
    std::array<std::array<int, 5>, HMAX> counts{};
    std::array<double, 5> utility{};
    int total = 0;
    int mask = 0;

    ReachResult() {
        width.fill(INF);
        utility.fill(-1e6);
    }
};

/**
 * Zero-allocation active-frontier reachability analysis over a Forecast.
 */
ReachResult compute_reach(
    const Forecast& f,
    int start_cell,
    const std::array<double, CMAX>* field = nullptr,
    const std::array<double, CMAX>* center_cost = nullptr
);

/**
 * Unweighted BFS distances over walkable cells (either current floor or custom open mask).
 */
void compute_bfs_distances(
    const TurnContext& ctx,
    int start_cell,
    std::array<int, CMAX>& dist_out,
    const uint8_t* open_mask = nullptr
);

}  // namespace beatbot

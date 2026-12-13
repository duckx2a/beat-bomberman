#include "FastSimulator.hpp"

#include <algorithm>
#include <cstring>

namespace beatbot {

void TurnContext::build(const ArenaTopology& topology, const DynamicState& snap, int agent_id) {
    topo = &topology;
    turn = snap.turn;
    me = agent_id;
    alive_count = 0;
    has_source_owners = false;

    const int C = topology.cells;
    const int grid_size = static_cast<int>(snap.crates_grid.size());
    for (int c = 0; c < C; ++c) {
        if (topology.collapse_turn[c] <= turn) {
            tile[c] = 2;  // Permanent or already-shrunk wall
        } else if (c < grid_size && snap.crates_grid[c] != 0) {
            tile[c] = 1;  // Crate '+'
        } else {
            tile[c] = 0;  // Floor '.'
        }
    }

    player_cell.fill(0);
    player_alive.fill(0);
    player_kills.fill(0.0);

    for (const auto& p : snap.players) {
        if (p.id < 0 || p.id >= topology.player_count) continue;
        const int px = std::clamp(p.x, 0, topology.width - 1);
        const int py = std::clamp(p.y, 0, topology.height - 1);
        player_cell[p.id] = topology.cell_index(px, py);
        player_alive[p.id] = p.alive ? 1 : 0;
        player_kills[p.id] = p.kill_share;
        if (p.alive) ++alive_count;
    }

    bombs.clear();
    for (const auto& b : snap.bombs) {
        if (b.x < 0 || b.y < 0 || b.x >= topology.width || b.y >= topology.height) continue;
        const int c = topology.cell_index(b.x, b.y);
        bombs.push(SimBomb{b.owner, c, b.explode_at, turn - 1});
    }

    std::fill_n(flame_expiry.begin(), C, -1);
    for (int id = 0; id < topology.player_count; ++id) {
        std::fill_n(source_expiry[id].begin(), C, -1);
    }

    for (const auto& f : snap.flames) {
        if (f.x < 0 || f.y < 0 || f.x >= topology.width || f.y >= topology.height) continue;
        const int c = topology.cell_index(f.x, f.y);
        if (f.last_lethal_turn > flame_expiry[c]) {
            flame_expiry[c] = f.last_lethal_turn;
        }
        if (f.owner >= 0 && f.owner < topology.player_count) {
            has_source_owners = true;
            if (f.last_lethal_turn > source_expiry[f.owner][c]) {
                source_expiry[f.owner][c] = f.last_lethal_turn;
            }
        }
    }
}

bool TurnContext::can_place_bomb(int player_id) const noexcept {
    if (player_id < 0 || player_id >= topo->player_count || !player_alive[player_id]) {
        return false;
    }
    const int my_cell = player_cell[player_id];
    if (topo->collapse_turn[my_cell] <= turn) {
        return false;
    }
    int active = 0;
    for (int i = 0; i < bombs.count; ++i) {
        const SimBomb& b = bombs.data[i];
        if (topo->collapse_turn[b.cell] <= turn) continue;
        if (b.cell == my_cell) return false;
        if (b.owner == player_id) ++active;
    }
    return active < topo->bomb_capacity;
}

void Forecast::simulate(
    const TurnContext& ctx,
    const SimBombList& input_bombs,
    int max_horizon,
    bool track_provenance
) {
    topo = ctx.topo;
    cells = topo->cells;
    const int rem_limit = std::max(1, topo->max_turns - ctx.turn);
    const int rem_ext = std::max(1, topo->extinction_turn - ctx.turn);
    horizon = std::max(1, std::min({max_horizon, HMAX, rem_limit, rem_ext}));

    std::array<uint8_t, CMAX> g{};
    std::memcpy(g.data(), ctx.tile.data(), cells);

    std::array<int, CMAX> expiry{};
    std::memcpy(expiry.data(), ctx.flame_expiry.data(), cells * sizeof(int));
    std::fill_n(destroyed.begin(), cells, INF);

    std::array<std::array<int, CMAX>, MAX_PLAYERS> src_exp{};
    if (track_provenance) {
        for (int id = 0; id < topo->player_count; ++id) {
            std::memcpy(src_exp[id].data(), ctx.source_expiry[id].data(), cells * sizeof(int));
        }
    }

    SimBombList bs = input_bombs;

    std::array<int, CMAX> bomb_at{};
    std::array<uint8_t, CMAX> hit{};
    std::array<uint16_t, CMAX> hit_owner{};
    std::array<int, MAX_SIM_BOMBS> q{};

    const int P = topo->player_count;
    const int R = topo->bomb_range;
    const int FIRE = topo->flame_duration;

    for (int k = 0; k < horizon; ++k) {
        const int now = ctx.turn + k;

        // Phase 1: Shrink ring collapses outer cells immediately
        if (now >= topo->first_shrink_turn &&
            ((now - topo->first_shrink_turn) % topo->shrink_interval == 0)) {
            for (int c = 0; c < cells; ++c) {
                if (topo->collapse_turn[c] <= now) {
                    g[c] = 2;
                    expiry[c] = -1;
                }
            }
            int out = 0;
            for (int i = 0; i < bs.count; ++i) {
                if (g[bs.data[i].cell] != 2) {
                    bs.data[out++] = bs.data[i];
                }
            }
            bs.count = out;
        }

        // Phase 2 & 3 snapshot: walkable floor & bomb occupancy
        std::fill_n(bomb_at.begin(), cells, -1);
        std::memset(occupied[k].data(), 0, cells);
        for (int i = 0; i < bs.count; ++i) {
            if (bs.data[i].born_turn <= now) {
                const int bc = bs.data[i].cell;
                bomb_at[bc] = i;
                occupied[k][bc] = 1;
            }
        }

        for (int c = 0; c < cells; ++c) {
            open[k][c] = (g[c] == 0) ? 1 : 0;
        }

        // Phase 4: Detonations & BFS chain reactions on start-of-phase snapshot
        uint32_t exploded_mask = 0;
        int qh = 0, qt = 0;
        for (int i = 0; i < bs.count; ++i) {
            if (bs.data[i].born_turn <= now &&
                (bs.data[i].explode_at <= now || expiry[bs.data[i].cell] >= now)) {
                exploded_mask |= (1U << i);
                q[qt++] = i;
            }
        }

        if (qt > 0) {
            std::memset(hit.data(), 0, cells);
            if (track_provenance) {
                std::memset(hit_owner.data(), 0, cells * sizeof(uint16_t));
            }
            while (qh < qt) {
                const int idx = q[qh++];
                const SimBomb& b = bs.data[idx];
                const int bc = b.cell;
                const uint16_t owner_bit = (b.owner >= 0 && b.owner < MAX_PLAYERS)
                    ? static_cast<uint16_t>(1U << b.owner)
                    : 0;
                hit[bc] = 1;
                if (track_provenance) hit_owner[bc] |= owner_bit;

                for (int d = 0; d < 4; ++d) {
                    for (int r = 0; r < R; ++r) {
                        const int z = topo->ray[bc][d][r];
                        if (z < 0 || g[z] == 2) break;
                        hit[z] = 1;
                        if (track_provenance) hit_owner[z] |= owner_bit;
                        if (g[z] == 1) break;  // Crate stops ray
                        const int other = bomb_at[z];
                        if (other >= 0) {
                            if (!(exploded_mask & (1U << other))) {
                                exploded_mask |= (1U << other);
                                q[qt++] = other;
                            }
                            break;  // Bomb stops ray
                        }
                    }
                }
            }

            // Remove exploded bombs
            int out = 0;
            for (int i = 0; i < bs.count; ++i) {
                if (!(exploded_mask & (1U << i))) {
                    bs.data[out++] = bs.data[i];
                }
            }
            bs.count = out;

            // Phase 5: Apply crate destruction and new flames
            const int new_exp = now + FIRE - 1;
            for (int c = 0; c < cells; ++c) {
                if (hit[c]) {
                    if (new_exp > expiry[c]) expiry[c] = new_exp;
                    if (g[c] == 1) {
                        g[c] = 0;
                        destroyed[c] = k;
                    }
                }
                safe[k][c] = (g[c] == 0 && expiry[c] < now) ? 1 : 0;
                if (track_provenance) {
                    uint16_t omask = 0;
                    if (g[c] != 2) {
                        const uint16_t ho = hit_owner[c];
                        for (int id = 0; id < P; ++id) {
                            if (ho & (1U << id)) {
                                if (new_exp > src_exp[id][c]) src_exp[id][c] = new_exp;
                            }
                            if (src_exp[id][c] >= now) {
                                omask |= static_cast<uint16_t>(1U << id);
                            }
                        }
                    }
                    owners[k][c] = omask;
                }
            }
        } else {
            // Fast path: no explosions this turn
            for (int c = 0; c < cells; ++c) {
                safe[k][c] = (g[c] == 0 && expiry[c] < now) ? 1 : 0;
            }
            if (track_provenance) {
                for (int c = 0; c < cells; ++c) {
                    uint16_t omask = 0;
                    if (g[c] != 2) {
                        for (int id = 0; id < P; ++id) {
                            if (src_exp[id][c] >= now) {
                                omask |= static_cast<uint16_t>(1U << id);
                            }
                        }
                    }
                    owners[k][c] = omask;
                }
            }
        }
    }

    // Backward viability DP
    for (int c = 0; c < cells; ++c) {
        viable[horizon][c] = (g[c] == 0) ? 1 : 0;
    }
    for (int k = horizon - 1; k >= 0; --k) {
        const auto& open_k = open[k];
        const auto& occ_k = occupied[k];
        const auto& safe_k = safe[k];
        const auto& next_v = viable[k + 1];
        auto& cur_v = viable[k];
        for (int c = 0; c < cells; ++c) {
            if (!open_k[c]) {
                cur_v[c] = 0;
                continue;
            }
            uint8_t ok = 0;
            const auto& nb = topo->neighbor[c];
            for (int d = 0; d < 5; ++d) {
                int z = nb[d];
                if (z < 0 || !open_k[z] || (occ_k[z] && z != c)) z = c;
                if (safe_k[z] && next_v[z]) {
                    ok = 1;
                    break;
                }
            }
            cur_v[c] = ok;
        }
    }
}

void Forecast::rebuild_viable() {
    std::fill_n(viable[horizon].begin(), cells, 1);
    for (int k = horizon - 1; k >= 0; --k) {
        const auto& open_k = open[k];
        const auto& occ_k = occupied[k];
        const auto& safe_k = safe[k];
        const auto& next_v = viable[k + 1];
        auto& cur_v = viable[k];
        for (int c = 0; c < cells; ++c) {
            if (!open_k[c]) {
                cur_v[c] = 0;
                continue;
            }
            uint8_t ok = 0;
            const auto& nb = topo->neighbor[c];
            for (int d = 0; d < 5; ++d) {
                int z = nb[d];
                if (z < 0 || !open_k[z] || (occ_k[z] && z != c)) z = c;
                if (safe_k[z] && next_v[z]) {
                    ok = 1;
                    break;
                }
            }
            cur_v[c] = ok;
        }
    }
}

ReachResult compute_reach(
    const Forecast& f,
    int start_cell,
    const std::array<double, CMAX>* field,
    const std::array<double, CMAX>* center_cost
) {
    ReachResult r;
    const int H = f.horizon;
    const ArenaTopology& topo = *f.topo;

    // Sparse active-frontier tracking avoids scanning all CMAX empty cells each step
    std::array<uint8_t, CMAX> cur_mask{};
    std::array<uint8_t, CMAX> nxt_mask{};
    std::array<int, CMAX> cur_list{};
    std::array<int, CMAX> nxt_list{};
    int cur_n = 0;

    cur_mask[start_cell] = 31;
    cur_list[cur_n++] = start_cell;

    for (int k = 0; k < H; ++k) {
        int nxt_n = 0;
        const auto& open_k = f.open[k];
        const auto& occ_k = f.occupied[k];
        const auto& safe_k = f.safe[k];
        const auto& viable_next = f.viable[k + 1];

        for (int idx = 0; idx < cur_n; ++idx) {
            const int c = cur_list[idx];
            const uint8_t m = cur_mask[c];
            cur_mask[c] = 0;  // Clear for reuse next step
            if (!open_k[c]) continue;

            const auto& nb = topo.neighbor[c];
            for (int d = 0; d < 5; ++d) {
                int z = nb[d];
                if (z < 0 || !open_k[z] || (occ_k[z] && z != c)) z = c;
                if (safe_k[z]) {
                    const uint8_t add = (k == 0) ? static_cast<uint8_t>(1U << d) : m;
                    if (nxt_mask[z] == 0) {
                        nxt_list[nxt_n++] = z;
                    }
                    nxt_mask[z] |= add;
                }
            }
        }

        if (nxt_n == 0) {
            cur_n = 0;
            break;
        }

        for (int idx = 0; idx < nxt_n; ++idx) {
            const int c = nxt_list[idx];
            const uint8_t m = nxt_mask[c];
            const bool is_viable = (viable_next[c] != 0);
            for (int d = 0; d < 5; ++d) {
                if (m & (1U << d)) {
                    r.life[d] = k + 1;
                    if (is_viable) {
                        ++r.counts[k][d];
                    }
                    if (k == H - 1) {
                        ++r.count[d];
                        if (field != nullptr) {
                            const double fv = (*field)[c];
                            const double u = (fv > -1e5)
                                ? fv
                                : (center_cost != nullptr ? -0.35 * (*center_cost)[c] : -1e5);
                            if (u > r.utility[d]) r.utility[d] = u;
                        }
                    }
                }
            }
        }

        std::swap(cur_mask, nxt_mask);
        std::swap(cur_list, nxt_list);
        cur_n = nxt_n;
    }

    r.total = cur_n;
    for (int d = 0; d < 5; ++d) {
        if (r.count[d] > 0) r.mask |= (1 << d);
        const int w_lim = std::min(7, H);
        for (int k = 1; k < w_lim; ++k) {
            if (r.counts[k][d] < r.width[d]) {
                r.width[d] = r.counts[k][d];
            }
        }
        if (w_lim <= 1) r.width[d] = r.count[d];
    }
    return r;
}

void compute_bfs_distances(
    const TurnContext& ctx,
    int start_cell,
    std::array<int, CMAX>& dist_out,
    const uint8_t* open_mask
) {
    const int C = ctx.topo->cells;
    std::fill_n(dist_out.begin(), C, INF);
    if (start_cell < 0 || start_cell >= C) return;

    std::array<int, CMAX> q{};
    int head = 0, tail = 0;
    dist_out[start_cell] = 0;
    q[tail++] = start_cell;

    const ArenaTopology& topo = *ctx.topo;
    while (head < tail) {
        const int c = q[head++];
        const int nd = dist_out[c] + 1;
        const auto& nb = topo.neighbor[c];
        for (int d = 0; d < 4; ++d) {
            const int z = nb[d];
            if (z < 0 || dist_out[z] != INF) continue;
            const bool walkable = (open_mask != nullptr) ? (open_mask[z] != 0) : (ctx.tile[z] == 0);
            if (walkable) {
                dist_out[z] = nd;
                q[tail++] = z;
            }
        }
    }
}

}  // namespace beatbot

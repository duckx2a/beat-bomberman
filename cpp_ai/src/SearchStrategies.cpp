#include "ISearchStrategy.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <functional>
#include <queue>
#include <stdexcept>
#include <utility>
#include <vector>

#include "EndgameSolver.hpp"
#include "MovementGame.hpp"

namespace beatbot {

namespace {

using Clock = std::chrono::steady_clock;

struct Decision {
    int dir = 4;
    int bomb = 0;
    double score = -1e100;
};

struct StrategicContext {
    std::array<int, CMAX> dist_me{};
    std::array<int, CMAX> enemy_dist{};
    std::array<int, CMAX> degree{};
    std::array<double, CMAX> center_cost{};
    std::array<double, CMAX> box_value{};
    std::array<double, CMAX> tunnel_risk{};
    std::array<double, CMAX> field{};
    double accessible_center = INF;

    void compute(
        const TurnContext& ctx,
        const Forecast& normal,
        AgentMemory& mem,
        bool compute_tunnels
    ) {
        const ArenaTopology& topo = *ctx.topo;
        const int C = topo.cells;
        const int mine = ctx.player_cell[ctx.me];

        for (int c = 0; c < C; ++c) mem.visits[c] *= 0.89;
        mem.visits[mine] += 1.0;

        compute_bfs_distances(ctx, mine, dist_me);
        std::fill_n(enemy_dist.begin(), C, INF);

        std::array<int, CMAX> tmp_dist{};
        for (int id = 0; id < topo.player_count; ++id) {
            if (id != ctx.me && ctx.player_alive[id]) {
                compute_bfs_distances(ctx, ctx.player_cell[id], tmp_dist);
                for (int c = 0; c < C; ++c) {
                    if (tmp_dist[c] < enemy_dist[c]) enemy_dist[c] = tmp_dist[c];
                }
            }
        }

        // Weighted Dijkstra from deepest remaining ring (walking through crates costs 7.0)
        std::fill_n(center_cost.begin(), C, static_cast<double>(INF));
        using PQItem = std::pair<double, int>;
        std::priority_queue<PQItem, std::vector<PQItem>, std::greater<PQItem>> pq;

        int deepest_collapse = 0;
        for (int c = 0; c < C; ++c) {
            if (ctx.tile[c] != 2 && topo.collapse_turn[c] > deepest_collapse) {
                deepest_collapse = topo.collapse_turn[c];
            }
        }
        const int interval = topo.shrink_interval;
        for (int c = 0; c < C; ++c) {
            if (ctx.tile[c] != 2 && topo.collapse_turn[c] >= deepest_collapse - interval) {
                center_cost[c] = static_cast<double>(deepest_collapse - topo.collapse_turn[c]) / interval;
                pq.push({center_cost[c], c});
            }
        }
        while (!pq.empty()) {
            const auto [v, c] = pq.top();
            pq.pop();
            if (v > center_cost[c] + 1e-9) continue;
            const double step_cost = (ctx.tile[c] == 1) ? 7.0 : 1.0;
            const auto& nb = topo.neighbor[c];
            for (int d = 0; d < 4; ++d) {
                const int z = nb[d];
                if (z < 0 || ctx.tile[z] == 2) continue;
                const double nv = v + step_cost;
                if (nv < center_cost[z]) {
                    center_cost[z] = nv;
                    pq.push({nv, z});
                }
            }
        }

        accessible_center = INF;
        for (int c = 0; c < C; ++c) {
            if (dist_me[c] < INF && center_cost[c] < accessible_center) {
                accessible_center = center_cost[c];
            }
        }

        const int R = topo.bomb_range;
        for (int c = 0; c < C; ++c) {
            int deg = 0;
            const auto& nb = topo.neighbor[c];
            for (int d = 0; d < 4; ++d) {
                const int z = nb[d];
                if (z >= 0 && ctx.tile[z] == 0) ++deg;
            }
            degree[c] = deg;
            box_value[c] = 0.0;
            tunnel_risk[c] = 0.0;

            if (ctx.tile[c] != 0) continue;
            for (int d = 0; d < 4; ++d) {
                for (int r = 0; r < R; ++r) {
                    const int z = topo.ray[c][d][r];
                    if (z < 0 || ctx.tile[z] == 2) break;
                    if (ctx.tile[z] == 1) {
                        if (normal.destroyed[z] == INF) {
                            box_value[c] += (accessible_center <= 2.0 ? 0.35 : 1.0)
                                + 0.12 * std::max(0.0, center_cost[c] - center_cost[z]);
                        }
                        break;
                    }
                }
            }
        }

        if (compute_tunnels) {
            for (int c = 0; c < C; ++c) {
                if (ctx.tile[c] != 0 || degree[c] >= 3) continue;
                int dirs[4], dn = 0;
                for (int d = 0; d < 4; ++d) {
                    const int z = topo.neighbor[c][d];
                    if (z >= 0 && ctx.tile[z] == 0) dirs[dn++] = d;
                }
                if (dn == 2 && (dirs[0] ^ 1) != dirs[1]) continue;
                int exits = 0, contested = 0, longest = 0, shortest = INF;
                for (int ii = 0; ii < dn; ++ii) {
                    const int d = dirs[ii];
                    int z = c, len = 0;
                    while (true) {
                        const int v = topo.neighbor[z][d];
                        if (v < 0 || ctx.tile[v] != 0) break;
                        z = v;
                        ++len;
                        bool junction = false;
                        for (int e = 0; e < 4; ++e) {
                            if (e != d && e != (d ^ 1)) {
                                const int q = topo.neighbor[z][e];
                                if (q >= 0 && ctx.tile[q] == 0) {
                                    junction = true;
                                    break;
                                }
                            }
                        }
                        if (junction) {
                            ++exits;
                            if (len > longest) longest = len;
                            if (len < shortest) shortest = len;
                            if (enemy_dist[z] <= len + 1) ++contested;
                            break;
                        }
                    }
                }
                if (exits > 0 && contested == exits) {
                    tunnel_risk[c] = (exits == 1)
                        ? (13.0 + 1.2 * std::min(shortest, 5))
                        : (8.0 + 1.8 * std::min(shortest, 4));
                } else if (exits == 2 && contested > 0 && longest >= 4) {
                    tunnel_risk[c] = 5.0;
                }
            }
        }

        // Reverse distance transform of cell objective values
        std::fill_n(field.begin(), C, -1e6);
        std::priority_queue<std::pair<double, int>> goals;
        const int center_rush_lead = std::min(45, std::max(12, topo.first_shrink_turn / 3));
        const int collapse_warn = std::min(30, std::max(14, topo.shrink_interval * 3 / 2));
        const double center_weight = (ctx.turn > topo.first_shrink_turn - center_rush_lead) ? 0.41 : 0.26;
        for (int c = 0; c < C; ++c) {
            if (ctx.tile[c] != 0) continue;
            const int remain = topo.collapse_turn[c] - ctx.turn;
            double v = -center_weight * center_cost[c] + 0.32 * std::min(3, degree[c]);
            if (remain < collapse_warn) v -= static_cast<double>(collapse_warn - remain);
            if (remain < dist_me[c] + 10) v -= 20.0;
            v += 1.65 * box_value[c];
            if (ctx.alive_count == 2 && enemy_dist[c] < INF) {
                v += std::max(-3.0, 2.4 - 0.55 * std::abs(enemy_dist[c] - 4));
            } else if (enemy_dist[c] < 7) {
                v -= 1.15 * (7 - enemy_dist[c]);
            }
            v -= 0.42 * mem.visits[c];
            field[c] = v;
            goals.push({v, c});
        }

        while (!goals.empty()) {
            const auto [v, c] = goals.top();
            goals.pop();
            if (v + 1e-8 < field[c]) continue;
            const auto& nb = topo.neighbor[c];
            for (int d = 0; d < 4; ++d) {
                const int z = nb[d];
                if (z >= 0 && ctx.tile[z] == 0) {
                    const double nv = v - 0.72;
                    if (nv > field[z] + 1e-8) {
                        field[z] = nv;
                        goals.push({nv, z});
                    }
                }
            }
        }
    }
};

struct ThreatScenario {
    int owner = 0;
    int cell = 0;
    int delay = 0;
    double weight = 1.0;
    int second_cell = -1;
    int second_delay = 0;
};

struct SearchProfile {
    int horizon = 12;
    int threat_max_depth = 3;
    int max_single_threats = 48;
    int max_paired_threats = 12;
    bool use_tunnels = true;
    bool use_width_metrics = true;
    bool use_block_anticipation = true;
    bool use_volley = true;
    bool use_combined_envelope = true;
    bool use_paired_chains = true;
    int collision_rivals = 2;
    int collision_depth = 7;
    int collision_budget_ms = 6;
    int threat_budget_no_bomb_ms = 12;
    int threat_budget_bomb_ms = 22;
    bool use_endgame_solver = true;
    int endgame_max_cells = 64;
    int endgame_max_depth = 9;
    int endgame_budget_ms = 32;
    double attack_scale = 1.0;
    double noise_scale = 0.055;
    double softmax_temp = 0.0;  // 0 = deterministic argmax
    // Human-like pacing knobs (0 = full-speed competitive bot)
    double pause_prob = 0.0;
    int bomb_cooldown = 0;
    double fresh_enemy_bomb_ignore_prob = 0.0;
    double second_bomb_prob = 1.0;
};

void update_tracking_before_turn(const TurnContext& ctx, AgentMemory& mem) {
    const ArenaTopology& topo = *ctx.topo;
    const int mine = ctx.player_cell[ctx.me];
    if (mem.last_requested < 4 && mine == mem.last_origin) {
        mem.blocked_cell = topo.neighbor[mine][mem.last_requested];
        ++mem.block_streak;
    } else {
        mem.block_streak = 0;
        mem.blocked_cell = -1;
    }
    for (int id = 0; id < topo.player_count; ++id) {
        if (mem.prev_cell[id] >= 0) {
            for (int d = 0; d < 4; ++d) {
                if (topo.neighbor[mem.prev_cell[id]][d] == ctx.player_cell[id]) {
                    mem.last_move[id] = d;
                    break;
                }
            }
        }
    }
}

void update_tracking_after_turn(const TurnContext& ctx, AgentMemory& mem, int chosen_dir) {
    const ArenaTopology& topo = *ctx.topo;
    for (int id = 0; id < topo.player_count; ++id) {
        mem.prev_cell[id] = ctx.player_cell[id];
    }
    mem.last_origin = ctx.player_cell[ctx.me];
    mem.last_requested = chosen_dir;
}

std::vector<ThreatScenario> enumerate_threats(
    const TurnContext& ctx,
    const Forecast& f,
    const SearchProfile& prof
) {
    const ArenaTopology& topo = *ctx.topo;
    const int C = topo.cells;
    std::array<int, CMAX> future_dist{};
    compute_bfs_distances(ctx, ctx.player_cell[ctx.me], future_dist, f.open[f.horizon - 1].data());

    std::vector<std::pair<int, int>> near;
    for (int id = 0; id < topo.player_count; ++id) {
        if (id != ctx.me && ctx.player_alive[id]) {
            const int d = future_dist[ctx.player_cell[id]];
            if (d <= 9) near.push_back({d, id});
        }
    }
    std::sort(near.begin(), near.end());

    std::vector<ThreatScenario> singles;
    std::vector<ThreatScenario> paired;
    singles.reserve(64);

    for (const auto& [dist, id] : near) {
        std::array<uint8_t, CMAX> current{};
        std::array<uint8_t, CMAX> next{};
        current[ctx.player_cell[id]] = 1;
        const int depth = std::min(prof.threat_max_depth, dist <= 6 ? 3 : 1);

        for (int k = 0; k <= depth && k < f.horizon; ++k) {
            int active = 0;
            for (int bi = 0; bi < ctx.bombs.count; ++bi) {
                if (ctx.bombs.data[bi].owner == id && f.occupied[k][ctx.bombs.data[bi].cell]) {
                    ++active;
                }
            }
            std::fill_n(next.begin(), C, 0);
            const double w = std::pow(0.84, k);
            for (int c = 0; c < C; ++c) {
                if (!current[c] || !f.open[k][c]) continue;
                if (active < topo.bomb_capacity && !f.occupied[k][c] && future_dist[c] <= 7) {
                    singles.push_back(ThreatScenario{id, c, k, w, -1, 0});
                }
                if (k < depth) {
                    for (int d = 0; d < 5; ++d) {
                        const int z = f.dest(k, c, d);
                        if (f.safe[k][z]) next[z] = 1;
                    }
                }
            }
            current = next;
        }

        // 2-bomb chain-extension threat: enemy drops bomb #1 now, moves along legal path, drops bomb #2 in line
        if (prof.use_paired_chains && f.horizon > 1 && ctx.can_place_bomb(id)) {
            const int first = ctx.player_cell[id];
            const int fx = topo.cell_x(first);
            const int fy = topo.cell_y(first);
            std::array<uint8_t, CMAX> reach_c{};
            std::array<uint8_t, CMAX> follow_c{};
            std::array<uint8_t, CMAX> seen{};
            reach_c[first] = 1;

            for (int k = 0; k <= depth && k < f.horizon; ++k) {
                int active = 1;
                for (int bi = 0; bi < ctx.bombs.count; ++bi) {
                    if (ctx.bombs.data[bi].owner == id && f.occupied[k][ctx.bombs.data[bi].cell]) {
                        ++active;
                    }
                }
                std::fill_n(follow_c.begin(), C, 0);
                for (int c = 0; c < C; ++c) {
                    if (!reach_c[c] || !f.open[k][c]) continue;
                    const int cx = topo.cell_x(c);
                    const int cy = topo.cell_y(c);
                    const int mdist = std::abs(cx - fx) + std::abs(cy - fy);
                    if (k > 0 && c != first && !seen[c] && active < topo.bomb_capacity &&
                        !f.occupied[k][c] && (cx == fx || cy == fy) && mdist <= topo.bomb_range) {
                        paired.push_back(ThreatScenario{
                            id, first, 0, 0.60 * std::pow(0.84, k - 1), c, k
                        });
                        seen[c] = 1;
                    }
                    if (k < depth) {
                        for (int d = 0; d < 5; ++d) {
                            const int z = f.dest(k, c, d);
                            if ((z != first || c == first) && f.safe[k][z]) follow_c[z] = 1;
                        }
                    }
                }
                reach_c = follow_c;
            }
        }
    }

    auto cmp = [&](const ThreatScenario& a, const ThreatScenario& b) {
        const double va = (a.delay ? 2.0 * std::max(a.delay, a.second_delay) : -10.0)
            + 0.35 * future_dist[a.cell];
        const double vb = (b.delay ? 2.0 * std::max(b.delay, b.second_delay) : -10.0)
            + 0.35 * future_dist[b.cell];
        return va < vb;
    };
    std::stable_sort(singles.begin(), singles.end(), cmp);
    if (static_cast<int>(singles.size()) > prof.max_single_threats) {
        singles.resize(prof.max_single_threats);
    }
    if (!paired.empty()) {
        std::stable_sort(paired.begin(), paired.end(), cmp);
        if (static_cast<int>(paired.size()) > prof.max_paired_threats) {
            paired.resize(prof.max_paired_threats);
        }
        singles.insert(singles.end(), paired.begin(), paired.end());
    }
    return singles;
}

void compute_collision_values(
    const TurnContext& ctx,
    const StrategicContext& strat,
    const SearchProfile& prof,
    AgentMemory& mem,
    const std::atomic<bool>& stop_flag,
    Clock::time_point start_time,
    double out_values[2][5]
) {
    if (prof.collision_rivals <= 0) return;

    const ArenaTopology& topo = *ctx.topo;
    const auto deadline = start_time + std::chrono::milliseconds(prof.collision_budget_ms);
    const int max_dist = (ctx.alive_count == 2) ? 9 : 6;

    std::vector<std::pair<int, int>> rivals;
    for (int id = 0; id < topo.player_count; ++id) {
        if (id != ctx.me && ctx.player_alive[id] && strat.dist_me[ctx.player_cell[id]] <= max_dist) {
            rivals.push_back({strat.dist_me[ctx.player_cell[id]], id});
        }
    }
    std::sort(rivals.begin(), rivals.end());
    if (static_cast<int>(rivals.size()) > prof.collision_rivals) {
        rivals.resize(prof.collision_rivals);
    }

    Forecast f;
    for (const auto& [dist, enemy] : rivals) {
        if (stop_flag.load(std::memory_order_relaxed) || Clock::now() >= deadline) break;
        double local[2][5]{};
        bool rival_aborted = false;

        for (int place = 0; place < 2 && !rival_aborted; ++place) {
            if (place && !ctx.can_place_bomb(ctx.me)) continue;
            int worst[5];
            std::fill(worst, worst + 5, 1001);
            double average[5]{};
            int samples = 0;

            for (int eb = 0; eb < 2 && !rival_aborted; ++eb) {
                if (eb && !ctx.can_place_bomb(enemy)) continue;
                SimBombList bs = ctx.bombs;
                if (place) bs.push(SimBomb{ctx.me, ctx.player_cell[ctx.me], ctx.turn + topo.bomb_fuse, ctx.turn});
                if (eb) bs.push(SimBomb{enemy, ctx.player_cell[enemy], ctx.turn + topo.bomb_fuse, ctx.turn});

                f.simulate(ctx, bs, prof.horizon, true);
                MovementGame game(f, ctx, enemy, prof.collision_depth, mem.movement_memo, stop_flag, deadline);

                int moves[5], mn = 0;
                for (int ed = 0; ed < 5; ++ed) {
                    const int z = f.dest(0, ctx.player_cell[enemy], ed);
                    if (std::find(moves, moves + mn, z) == moves + mn) moves[mn++] = z;
                }

                for (int d = 0; d < 5 && !game.aborted; ++d) {
                    const int dest = f.dest(0, ctx.player_cell[ctx.me], d);
                    bool rational = false;
                    if (ctx.alive_count > 2) {
                        for (int j = 0; j < mn; ++j) {
                            if (game.enemy_can_live(0, ctx.player_cell[ctx.me], ctx.player_cell[enemy], dest, moves[j])) {
                                rational = true;
                                break;
                            }
                        }
                    }
                    for (int j = 0; j < mn; ++j) {
                        if (rational && !game.enemy_can_live(0, ctx.player_cell[ctx.me], ctx.player_cell[enemy], dest, moves[j])) {
                            continue;
                        }
                        const int val = game.transition(0, ctx.player_cell[ctx.me], ctx.player_cell[enemy], dest, moves[j]);
                        if (game.aborted) break;
                        if (val < worst[d]) worst[d] = val;
                        average[d] += val;
                    }
                }
                if (game.aborted) {
                    rival_aborted = true;
                    break;
                }
                samples += mn;
            }
            if (!rival_aborted) {
                for (int d = 0; d < 5; ++d) {
                    local[place][d] = (worst[d] < 0 ? 2.0 : 0.060) * worst[d]
                        + 0.012 * average[d] / std::max(1, samples);
                }
            }
        }
        if (rival_aborted) break;
        for (int b = 0; b < 2; ++b) {
            for (int d = 0; d < 5; ++d) out_values[b][d] += local[b][d];
        }
    }
}

ActionResult run_configurable_search(
    const ArenaTopology& topo,
    const DynamicState& state,
    int agent_id,
    AgentMemory& mem,
    const std::atomic<bool>& stop_flag,
    const ActionPublishFn& publish,
    const SearchProfile& prof
) {
    const auto start = Clock::now();
    TurnContext ctx;
    ctx.build(topo, state, agent_id);
    if (!ctx.player_alive[agent_id]) {
        return ActionResult{'S', 0};
    }
    const int mine = ctx.player_cell[agent_id];
    update_tracking_before_turn(ctx, mem);

    if (ctx.turn >= topo.extinction_turn) {
        const ActionResult res{'S', ctx.can_place_bomb(agent_id) ? 1 : 0};
        if (publish) publish(res);
        update_tracking_after_turn(ctx, mem, 4);
        return res;
    }

    // Optional human reaction lag on fresh distant enemy bombs
    SimBombList perceived_bombs = ctx.bombs;
    if (prof.fresh_enemy_bomb_ignore_prob > 0.0) {
        perceived_bombs.clear();
        for (int i = 0; i < ctx.bombs.count; ++i) {
            const SimBomb& b = ctx.bombs.data[i];
            const int rem = b.explode_at - ctx.turn;
            const bool is_fresh_enemy =
                (b.owner != agent_id) &&
                (rem >= topo.bomb_fuse - 1) &&
                (topo.manhattan(mine, b.cell) >= 2);
            const double drop_p = (rem >= topo.bomb_fuse)
                ? prof.fresh_enemy_bomb_ignore_prob
                : (0.45 * prof.fresh_enemy_bomb_ignore_prob);
            if (is_fresh_enemy && mem.next_unit() < drop_p) {
                continue;
            }
            perceived_bombs.push(b);
        }
    }

    // Stage 0: Fast baseline forecast & immediate safe fallback publish (<0.2ms)
    Forecast normal;
    normal.simulate(ctx, perceived_bombs, prof.horizon, false);
    const ReachResult quick_own = compute_reach(normal, mine);
    int stage0_dir = 4;
    {
        int best_life = -1;
        int best_cnt = -1;
        for (int d = 0; d < 5; ++d) {
            const int dest = normal.dest(0, mine, d);
            if (dest == mine && d != 4) continue;
            if (quick_own.life[d] > best_life ||
                (quick_own.life[d] == best_life && quick_own.count[d] > best_cnt)) {
                best_life = quick_own.life[d];
                best_cnt = quick_own.count[d];
                stage0_dir = d;
            }
        }
        if (publish) publish(ActionResult{DIR_CHARS[stage0_dir], 0});
    }

    if (stop_flag.load(std::memory_order_relaxed)) {
        update_tracking_after_turn(ctx, mem, stage0_dir);
        return ActionResult{DIR_CHARS[stage0_dir], 0};
    }

    // Human-like idle thinking pause when standing in a currently safe spot
    if (prof.pause_prob > 0.0 && quick_own.life[4] == normal.horizon) {
        bool safe_soon = true;
        for (int k = 0; k < std::min(3, normal.horizon); ++k) {
            if (!normal.safe[k][mine]) {
                safe_soon = false;
                break;
            }
        }
        if (safe_soon && mem.next_unit() < prof.pause_prob) {
            update_tracking_after_turn(ctx, mem, 4);
            const ActionResult paused{'S', 0};
            if (publish) publish(paused);
            return paused;
        }
    }

    // Stage 1: Strategic potential field + enemy reach baselines
    StrategicContext strat;
    strat.compute(ctx, normal, mem, prof.use_tunnels);

    double collision[2][5]{};
    if (!stop_flag.load(std::memory_order_relaxed)) {
        compute_collision_values(ctx, strat, prof, mem, stop_flag, start, collision);
    }

    std::array<ReachResult, MAX_PLAYERS> enemy_base{};
    for (int id = 0; id < topo.player_count; ++id) {
        if (id != agent_id && ctx.player_alive[id] && strat.dist_me[ctx.player_cell[id]] < 18) {
            enemy_base[id] = compute_reach(normal, ctx.player_cell[id]);
        }
    }

    // Stage 2: Evaluate (place in {0, 1}) x (dir in {0..4}) with threat scenarios
    struct Candidate {
        int dir = 4;
        int bomb = 0;
        int life = 0;
        double score = -1e100;
    };
    std::vector<Candidate> candidates;
    candidates.reserve(10);

    Decision best;
    Forecast f;
    Forecast combined;
    Forecast sf;
    bool can_bomb_me = ctx.can_place_bomb(agent_id);
    if (can_bomb_me && prof.bomb_cooldown > 0 &&
        (ctx.turn - mem.last_bomb_turn) < prof.bomb_cooldown) {
        can_bomb_me = false;
    }
    if (can_bomb_me && prof.second_bomb_prob < 1.0) {
        int my_active = 0;
        for (int i = 0; i < ctx.bombs.count; ++i) {
            if (ctx.bombs.data[i].owner == agent_id &&
                topo.collapse_turn[ctx.bombs.data[i].cell] > ctx.turn) {
                ++my_active;
            }
        }
        if (my_active >= 1 && mem.next_unit() >= prof.second_bomb_prob) {
            can_bomb_me = false;
        }
    }

    for (int place = 0; place < 2; ++place) {
        if (place && !can_bomb_me) continue;
        if (place && stop_flag.load(std::memory_order_relaxed)) break;

        SimBombList bs = perceived_bombs;
        if (place) bs.push(SimBomb{agent_id, mine, ctx.turn + topo.bomb_fuse, ctx.turn});
        f.simulate(ctx, bs, prof.horizon, false);
        const ReachResult own = compute_reach(f, mine, &strat.field, &strat.center_cost);

        double attack = 0.0;
        double excavate = 0.0;
        if (place) {
            const int C = topo.cells;
            for (int c = 0; c < C; ++c) {
                if (ctx.tile[c] == 1 && f.destroyed[c] < normal.destroyed[c]) {
                    excavate += (strat.accessible_center <= 2.0 ? 0.65 : 2.0)
                        + 0.25 * std::max(0.0, strat.center_cost[mine] - strat.center_cost[c]);
                }
            }
            for (int id = 0; id < topo.player_count; ++id) {
                if (id != agent_id && ctx.player_alive[id] && enemy_base[id].total > 0) {
                    const ReachResult after = compute_reach(f, ctx.player_cell[id]);
                    if (after.total == 0) {
                        attack += 85.0 * prof.attack_scale;
                    } else {
                        const double ratio = static_cast<double>(after.total) / enemy_base[id].total;
                        attack += 3.2 * prof.attack_scale * std::max(0.0, 1.0 - ratio);
                        const int n1 = popcount32(static_cast<uint32_t>(enemy_base[id].mask));
                        const int n2 = popcount32(static_cast<uint32_t>(after.mask));
                        attack += 0.7 * prof.attack_scale * std::max(0, n1 - n2);
                        int before_sp = 0, after_sp = 0;
                        const int check_k = std::min(4, f.horizon - 1);
                        for (int d = 0; d < 5; ++d) {
                            before_sp = std::max(before_sp, enemy_base[id].counts[check_k][d]);
                            after_sp = std::max(after_sp, after.counts[check_k][d]);
                        }
                        if (before_sp > 0) {
                            attack += 2.0 * prof.attack_scale *
                                std::max(0.0, 1.0 - static_cast<double>(after_sp) / before_sp);
                        }
                    }
                }
            }
        }

        double worst_risk[5]{}, mean_risk[5]{}, threat_space[5]{};
        int threat_n = 0;
        if (prof.max_single_threats > 0 && !stop_flag.load(std::memory_order_relaxed)) {
            const auto scenarios = enumerate_threats(ctx, f, prof);
            if (prof.use_combined_envelope && ctx.alive_count > 2) {
                combined = f;
            }

            SimBombList volley = bs;
            int volley_added = 0;
            for (const auto& s : scenarios) {
                if (s.delay == 0 && s.second_cell < 0) {
                    volley.push(SimBomb{s.owner, s.cell, ctx.turn + topo.bomb_fuse, ctx.turn});
                    ++volley_added;
                }
            }

            const auto threat_deadline = start + std::chrono::milliseconds(
                place ? prof.threat_budget_bomb_ms : prof.threat_budget_no_bomb_ms
            );
            int processed = 0;

            for (const auto& s : scenarios) {
                if (processed++ > 0 &&
                    (stop_flag.load(std::memory_order_relaxed) || Clock::now() >= threat_deadline)) {
                    break;
                }
                SimBombList test = bs;
                test.push(SimBomb{s.owner, s.cell, ctx.turn + s.delay + topo.bomb_fuse, ctx.turn + s.delay});
                if (s.second_cell >= 0) {
                    test.push(SimBomb{
                        s.owner, s.second_cell,
                        ctx.turn + s.second_delay + topo.bomb_fuse, ctx.turn + s.second_delay
                    });
                }
                sf.simulate(ctx, test, prof.horizon, false);

                // Verify enemy can legally reach second_cell under the modified forecast
                if (s.second_cell >= 0) {
                    std::array<uint8_t, CMAX> rc{}, fc{};
                    rc[s.cell] = 1;
                    for (int k = 0; k < s.second_delay; ++k) {
                        std::fill_n(fc.begin(), topo.cells, 0);
                        for (int c = 0; c < topo.cells; ++c) {
                            if (rc[c] && sf.open[k][c]) {
                                for (int d = 0; d < 5; ++d) {
                                    const int z = sf.dest(k, c, d);
                                    if (sf.safe[k][z]) fc[z] = 1;
                                }
                            }
                        }
                        rc = fc;
                    }
                    if (!rc[s.second_cell]) continue;
                }

                const ReachResult r = compute_reach(sf, mine);
                double w = s.weight;
                if (s.delay == 0 && !sf.viable[0][ctx.player_cell[s.owner]]) w *= 0.55;
                if (s.second_cell >= 0 && !sf.viable[s.second_delay][s.second_cell]) w *= 0.55;

                for (int d = 0; d < 5; ++d) {
                    const double risk = (r.life[d] < sf.horizon)
                        ? (115.0 + 8.0 * (sf.horizon - r.life[d])) * w
                        : 0.0;
                    if (risk > worst_risk[d]) worst_risk[d] = risk;
                    if (s.second_cell < 0) {
                        mean_risk[d] += risk;
                        threat_space[d] += std::log1p(static_cast<double>(r.count[d]));
                    }
                }

                if (s.second_cell >= 0) continue;
                if (prof.use_combined_envelope && ctx.alive_count > 2) {
                    for (int k = 0; k < f.horizon; ++k) {
                        for (int c = 0; c < topo.cells; ++c) {
                            combined.safe[k][c] &= sf.safe[k][c];
                            combined.open[k][c] &= sf.open[k][c];
                            combined.occupied[k][c] |= sf.occupied[k][c];
                        }
                    }
                }
                ++threat_n;
            }

            if (prof.use_volley && volley_added >= 2 && !stop_flag.load(std::memory_order_relaxed)) {
                sf.simulate(ctx, volley, prof.horizon, false);
                const ReachResult r = compute_reach(sf, mine);
                for (int d = 0; d < 5; ++d) {
                    const double risk = (r.life[d] < sf.horizon)
                        ? (100.0 + 6.0 * (sf.horizon - r.life[d]))
                        : 0.0;
                    if (risk > worst_risk[d]) worst_risk[d] = risk;
                    mean_risk[d] += risk;
                    threat_space[d] += std::log1p(static_cast<double>(r.count[d]));
                }
                ++threat_n;
            }
        }

        ReachResult robust = own;
        if (prof.use_combined_envelope && ctx.alive_count > 2 && threat_n > 0) {
            combined.rebuild_viable();
            robust = compute_reach(combined, mine);
        }

        for (int d = 0; d < 5; ++d) {
            const int dest = f.dest(0, mine, d);
            if (dest == mine && d != 4) continue;

            double value = static_cast<double>(own.life[d]) * 2000.0;
            if (own.life[d] == f.horizon) {
                value += 3.1 * strat.field[dest] + 0.55 * own.utility[d];
                value += 1.05 * std::log1p(static_cast<double>(own.count[d]));
                if (prof.use_width_metrics) {
                    value += 1.1 * std::log1p(static_cast<double>(own.width[d]));
                    for (int k = 1; k < std::min(6, f.horizon); ++k) {
                        value += 0.30 * std::log1p(static_cast<double>(own.counts[k][d]));
                    }
                }
                value -= 0.75 * mem.visits[dest];
                value -= (ctx.alive_count > 2 ? 2.8 : 1.5) * worst_risk[d];
                if (threat_n > 0) {
                    value += (0.50 * threat_space[d] - 0.20 * mean_risk[d]) / threat_n;
                }
                if (prof.use_combined_envelope && ctx.alive_count > 2 && threat_n > 0 &&
                    robust.life[d] < f.horizon) {
                    value -= 12.0 + 2.5 * (f.horizon - robust.life[d]);
                }
                if (dest == mine) value -= 0.25;
                for (int k = 1; k < std::min(5, f.horizon); ++k) {
                    if (!f.safe[k][dest]) {
                        value -= 0.6 * (5 - k);
                        break;
                    }
                }
                value += attack + excavate - (place ? 1.1 : 0.0);
            } else {
                value += attack * 5.0 + excavate;
            }

            // Same-turn destination contention / blocking risk
            if (prof.use_block_anticipation && dest != mine) {
                double block = 0.0;
                for (int id = 0; id < topo.player_count; ++id) {
                    if (id == agent_id || !ctx.player_alive[id] || !f.open[0][ctx.player_cell[id]]) continue;
                    const int ec = ctx.player_cell[id];
                    bool can = false;
                    for (int ed = 0; ed < 5; ++ed) {
                        if (f.dest(0, ec, ed) == dest) {
                            can = true;
                            break;
                        }
                    }
                    if (can) {
                        double w = (ec == dest) ? 0.60 : 0.25;
                        if (mem.prev_cell[id] >= 0 && ec != mem.prev_cell[id] &&
                            topo.neighbor[ec][mem.last_move[id]] == dest) {
                            w = 0.65;
                        }
                        if (w > block) block = w;
                    }
                }
                if (block > 0.0) {
                    if (own.life[4] < f.horizon) {
                        value -= block * (6000.0 + 2000.0 * (f.horizon - own.life[4]));
                    } else {
                        value -= block * (1.5 + std::max(0.0, worst_risk[4] - worst_risk[d]));
                    }
                }
            }

            if (strat.enemy_dist[dest] <= 4 && strat.degree[dest] < 2) value -= 4.0;
            if (prof.use_tunnels) {
                value -= strat.tunnel_risk[dest] * (ctx.alive_count > 2 ? 1.0 : 0.55);
            }
            if (dest == mem.blocked_cell && mem.block_streak > 0) {
                value -= 4.0 + std::min(5, mem.block_streak) * 1.5;
                value -= 2.5 * std::max(0.0, strat.field[dest] - strat.field[mine]);
            }
            value += collision[place][d];
            value += prof.noise_scale * mem.next_unit();

            candidates.push_back(Candidate{d, place, own.life[d], value});
            if (value > best.score) {
                best = Decision{d, place, value};
            }
        }
    }

    // Optional Boltzmann softmax over near-optimal safe moves (for organic Normal play)
    if (prof.softmax_temp > 0.0 && !candidates.empty()) {
        int max_life = 0;
        double top_score = -1e100;
        for (const auto& cand : candidates) {
            if (cand.life > max_life) max_life = cand.life;
        }
        for (const auto& cand : candidates) {
            if (cand.life == max_life && cand.score > top_score) top_score = cand.score;
        }
        double sum_w = 0.0;
        std::array<double, 10> weights{};
        for (size_t i = 0; i < candidates.size(); ++i) {
            const auto& cand = candidates[i];
            if (cand.life == max_life && (top_score - cand.score) <= 3.0 * prof.softmax_temp) {
                weights[i] = std::exp((cand.score - top_score) / prof.softmax_temp);
                sum_w += weights[i];
            }
        }
        if (sum_w > 0.0) {
            double draw = mem.next_unit() * sum_w;
            for (size_t i = 0; i < candidates.size(); ++i) {
                if (weights[i] <= 0.0) continue;
                draw -= weights[i];
                if (draw <= 0.0) {
                    best.dir = candidates[i].dir;
                    best.bomb = candidates[i].bomb;
                    best.score = candidates[i].score;
                    break;
                }
            }
        }
    }

    if (publish) publish(ActionResult{DIR_CHARS[best.dir], best.bomb});

    // Stage 4: Exact 2-player 64-cell bitboard Alpha-Beta + Fictitious Play Endgame Solver
    if (prof.use_endgame_solver &&
        ctx.alive_count == 2 &&
        topo.flame_duration == 2 &&
        topo.bomb_fuse == 4 &&
        !stop_flag.load(std::memory_order_relaxed)) {
        int spaces = 0;
        int enemy = -1;
        for (int c = 0; c < topo.cells; ++c) {
            if (ctx.tile[c] != 2) ++spaces;
        }
        for (int id = 0; id < topo.player_count; ++id) {
            if (id != agent_id && ctx.player_alive[id]) {
                enemy = id;
                break;
            }
        }
        bool clean = (enemy >= 0);
        for (int i = 0; i < ctx.bombs.count && clean; ++i) {
            const int ow = ctx.bombs.data[i].owner;
            if (ow != agent_id && ow != enemy) clean = false;
        }
        if (clean && ctx.has_source_owners) {
            for (int id = 0; id < topo.player_count && clean; ++id) {
                if (id == agent_id || id == enemy) continue;
                for (int c = 0; c < topo.cells; ++c) {
                    if (ctx.source_expiry[id][c] >= ctx.turn) {
                        clean = false;
                        break;
                    }
                }
            }
        }

        const auto endgame_deadline = start + std::chrono::milliseconds(prof.endgame_budget_ms);
        if (clean && spaces > 0 && spaces <= std::min(64, prof.endgame_max_cells) &&
            Clock::now() < endgame_deadline) {
            EndgameSolver solver(ctx, enemy, mem.endgame_tt, stop_flag, endgame_deadline, mem.rng);
            const auto [ed, eb] = solver.solve(
                best.dir,
                best.bomb,
                prof.endgame_max_depth,
                [&](int d, int b) {
                    if (publish) publish(ActionResult{DIR_CHARS[d], b});
                }
            );
            best.dir = ed;
            best.bomb = eb;
        }
    }

    if (best.bomb == 1) mem.last_bomb_turn = ctx.turn;
    update_tracking_after_turn(ctx, mem, best.dir);
    const ActionResult final_res{DIR_CHARS[best.dir], best.bomb};
    if (publish) publish(final_res);
    return final_res;
}

}  // namespace

DifficultyLevel parse_difficulty(const std::string& name) {
    std::string lower;
    lower.reserve(name.size());
    for (char ch : name) {
        lower.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(ch))));
    }
    if (lower == "easy" || lower == "novice") return DifficultyLevel::Easy;
    if (lower == "normal" || lower == "medium" || lower == "tactical") return DifficultyLevel::Normal;
    if (lower == "hard" || lower == "advanced") return DifficultyLevel::Hard;
    if (lower == "master" || lower == "nightmare" || lower == "insane") return DifficultyLevel::Master;
    throw std::invalid_argument("Unknown bot difficulty: " + name);
}

std::string difficulty_to_string(DifficultyLevel level) {
    switch (level) {
        case DifficultyLevel::Easy: return "easy";
        case DifficultyLevel::Normal: return "normal";
        case DifficultyLevel::Hard: return "hard";
        case DifficultyLevel::Master: return "master";
    }
    return "normal";
}

// ---------------------------------------------------------------------------
// Easy: NoviceStrategy (Beginner-friendly human pacing)
// ---------------------------------------------------------------------------
ActionResult NoviceStrategy::search(
    const ArenaTopology& topo,
    const DynamicState& state,
    int agent_id,
    AgentMemory& mem,
    const std::atomic<bool>& stop_flag,
    const ActionPublishFn& publish
) {
    TurnContext ctx;
    ctx.build(topo, state, agent_id);
    if (!ctx.player_alive[agent_id]) return ActionResult{'S', 0};

    const int mine = ctx.player_cell[agent_id];
    update_tracking_before_turn(ctx, mem);

    // Beginner reaction lag: always tracks own bombs & imminent explosions (rem <= 1),
    // but mostly reacts 2 beats late to human-placed bombs so players can trap it cleanly.
    SimBombList perceived;
    int my_active_bombs = 0;
    for (int i = 0; i < ctx.bombs.count; ++i) {
        const SimBomb& b = ctx.bombs.data[i];
        if (b.owner == agent_id && topo.collapse_turn[b.cell] > ctx.turn) {
            ++my_active_bombs;
            perceived.push(b);
            continue;
        }
        const int rem = b.explode_at - ctx.turn;
        const int mdist = topo.manhattan(mine, b.cell);
        if (rem <= 1) {
            perceived.push(b);  // Always notice bombs exploding now or next beat
        } else if (rem == 2 && (mdist <= 1 || mem.next_unit() < 0.30)) {
            perceived.push(b);  // Occasionally notice 2 turns ahead
        }
        // Ignore enemy bombs with rem >= 3 (beginner human reaction window)
    }

    constexpr int NOVICE_H = 4;
    Forecast normal;
    normal.simulate(ctx, perceived, NOVICE_H, false);
    const ReachResult own_no_bomb = compute_reach(normal, mine);

    // Publish safe fallback immediately
    int safe_d = 4;
    for (int d = 0; d < 5; ++d) {
        if (own_no_bomb.life[d] > own_no_bomb.life[safe_d]) safe_d = d;
    }
    if (publish) publish(ActionResult{DIR_CHARS[safe_d], 0});

    // Decay visits softly
    for (int c = 0; c < topo.cells; ++c) mem.visits[c] *= 0.84;
    mem.visits[mine] += 1.0;

    // Beginner cadence: ~30% chance to pause a beat when not in immediate danger
    if (own_no_bomb.life[4] >= std::min(2, normal.horizon) &&
        normal.safe[0][mine] &&
        (normal.horizon < 2 || normal.safe[1][mine]) &&
        mem.next_unit() < 0.30) {
        update_tracking_after_turn(ctx, mem, 4);
        const ActionResult paused{'S', 0};
        if (publish) publish(paused);
        return paused;
    }

    auto crate_score_at = [&](int c) -> int {
        int cnt = 0;
        for (int d = 0; d < 4; ++d) {
            for (int r = 0; r < topo.bomb_range; ++r) {
                const int z = topo.ray[c][d][r];
                if (z < 0 || ctx.tile[z] == 2) break;
                if (ctx.tile[z] == 1) {
                    if (normal.destroyed[z] == INF) ++cnt;
                    break;
                }
            }
        }
        return cnt;
    };

    bool near_target = crate_score_at(mine) > 0;
    if (!near_target) {
        for (int id = 0; id < topo.player_count; ++id) {
            if (id != agent_id && ctx.player_alive[id] &&
                topo.manhattan(mine, ctx.player_cell[id]) <= 2) {
                near_target = true;
                break;
            }
        }
    }

    // Gentle bombing rhythm: max 1 own bomb on board, >= 5 turns cooldown, 38% trigger rate
    const bool consider_bomb =
        ctx.can_place_bomb(agent_id) &&
        my_active_bombs == 0 &&
        (ctx.turn - mem.last_bomb_turn) >= 5 &&
        near_target &&
        (mem.next_unit() < 0.38);

    struct Cand {
        int dir = 4;
        int bomb = 0;
        int life = 0;
        double score = -1e100;
    };
    std::vector<Cand> cands;
    cands.reserve(10);

    const int cx_mid = topo.width / 2;
    const int cy_mid = topo.height / 2;

    Forecast f_bomb;
    for (int place = 0; place <= (consider_bomb ? 1 : 0); ++place) {
        const Forecast* pf = &normal;
        ReachResult own = own_no_bomb;
        if (place == 1) {
            // Check own bomb with horizon 5 so Easy doesn't trivially suicide on its own bomb
            SimBombList bs = perceived;
            bs.push(SimBomb{agent_id, mine, ctx.turn + topo.bomb_fuse, ctx.turn});
            f_bomb.simulate(ctx, bs, 5, false);
            pf = &f_bomb;
            own = compute_reach(f_bomb, mine);
        }

        for (int d = 0; d < 5; ++d) {
            const int dest = pf->dest(0, mine, d);
            if (dest == mine && d != 4) continue;
            if (place == 1 && (d == 4 || own.life[d] < pf->horizon || own.count[d] < 2)) continue;

            // Normalize life cap to NOVICE_H so place=1 (horizon 5) doesn't automatically dominate place=0
            const int eff_life = std::min(own.life[d], NOVICE_H);
            double s = static_cast<double>(eff_life) * 1000.0;
            if (eff_life == NOVICE_H) {
                s += 0.45 * std::log1p(static_cast<double>(own.count[d]));
                s += 1.0 * crate_score_at(dest);
                s -= 1.0 * mem.visits[dest];
                const int m_center = std::abs(topo.cell_x(dest) - cx_mid) +
                    std::abs(topo.cell_y(dest) - cy_mid);
                const double shrink_pull = (ctx.turn >= topo.first_shrink_turn - 8) ? 0.45 : 0.04;
                s -= shrink_pull * m_center;
                if (topo.collapse_turn[dest] - ctx.turn <= 4) s -= 10.0;
                if (dest == mine) s -= 0.15;
                if (place == 1) s += 1.1 * crate_score_at(mine) + 0.35;
            }
            cands.push_back(Cand{d, place, eff_life, s});
        }
    }

    int chosen_dir = safe_d;
    int chosen_bomb = 0;
    if (!cands.empty()) {
        int max_life = -1;
        double top_score = -1e100;
        for (const auto& c : cands) {
            if (c.life > max_life) max_life = c.life;
        }
        for (const auto& c : cands) {
            if (c.life == max_life && c.score > top_score) top_score = c.score;
        }

        // High-temperature Boltzmann softmax (T = 3.0) for relaxed, readable beginner movement
        constexpr double TEMP = 3.0;
        double total_w = 0.0;
        std::array<double, 10> w{};
        for (size_t i = 0; i < cands.size(); ++i) {
            if (cands[i].life == max_life) {
                const double diff = std::max(-15.0, (cands[i].score - top_score) / TEMP);
                w[i] = std::exp(diff);
                total_w += w[i];
            }
        }
        if (total_w > 0.0) {
            double draw = mem.next_unit() * total_w;
            for (size_t i = 0; i < cands.size(); ++i) {
                if (w[i] <= 0.0) continue;
                draw -= w[i];
                if (draw <= 0.0) {
                    chosen_dir = cands[i].dir;
                    chosen_bomb = cands[i].bomb;
                    break;
                }
            }
        }
    }

    if (chosen_bomb == 1) mem.last_bomb_turn = ctx.turn;
    update_tracking_after_turn(ctx, mem, chosen_dir);
    const ActionResult res{DIR_CHARS[chosen_dir], chosen_bomb};
    if (publish) publish(res);
    return res;
}

// ---------------------------------------------------------------------------
// Normal: TacticalStrategy (Fair human-paced default opponent)
// ---------------------------------------------------------------------------
ActionResult TacticalStrategy::search(
    const ArenaTopology& topo,
    const DynamicState& state,
    int agent_id,
    AgentMemory& mem,
    const std::atomic<bool>& stop_flag,
    const ActionPublishFn& publish
) {
    SearchProfile prof{};
    prof.horizon = 6;
    prof.threat_max_depth = 0;
    prof.max_single_threats = 0;       // Reacts to placed bombs rather than predicting simultaneous drops
    prof.max_paired_threats = 0;
    prof.use_tunnels = false;
    prof.use_width_metrics = false;
    prof.use_block_anticipation = false;
    prof.use_volley = false;
    prof.use_combined_envelope = false;
    prof.use_paired_chains = false;
    prof.collision_rivals = 0;
    prof.use_endgame_solver = false;
    prof.attack_scale = 0.35;
    prof.noise_scale = 1.5;
    prof.softmax_temp = 1.6;
    prof.pause_prob = 0.14;
    prof.bomb_cooldown = 3;
    prof.fresh_enemy_bomb_ignore_prob = 0.65;
    prof.second_bomb_prob = 0.25;
    prof.threat_budget_no_bomb_ms = 2;
    prof.threat_budget_bomb_ms = 3;
    return run_configurable_search(topo, state, agent_id, mem, stop_flag, publish, prof);
}

// ---------------------------------------------------------------------------
// Hard: AdvancedSearchStrategy
// ---------------------------------------------------------------------------
ActionResult AdvancedSearchStrategy::search(
    const ArenaTopology& topo,
    const DynamicState& state,
    int agent_id,
    AgentMemory& mem,
    const std::atomic<bool>& stop_flag,
    const ActionPublishFn& publish
) {
    SearchProfile prof{};
    prof.horizon = 10;
    prof.threat_max_depth = 1;
    prof.max_single_threats = 16;
    prof.max_paired_threats = 0;
    prof.use_tunnels = true;
    prof.use_width_metrics = true;
    prof.use_block_anticipation = true;
    prof.use_volley = false;
    prof.use_combined_envelope = false;
    prof.use_paired_chains = false;
    prof.collision_rivals = 0;
    prof.collision_depth = 5;
    prof.collision_budget_ms = 3;
    prof.threat_budget_no_bomb_ms = 6;
    prof.threat_budget_bomb_ms = 10;
    prof.use_endgame_solver = false;
    prof.attack_scale = 0.85;
    prof.noise_scale = 0.25;
    prof.softmax_temp = 0.0;
    return run_configurable_search(topo, state, agent_id, mem, stop_flag, publish, prof);
}

// ---------------------------------------------------------------------------
// Master: MasterSearchStrategy (Optimized Astra + Mohen++)
// ---------------------------------------------------------------------------
ActionResult MasterSearchStrategy::search(
    const ArenaTopology& topo,
    const DynamicState& state,
    int agent_id,
    AgentMemory& mem,
    const std::atomic<bool>& stop_flag,
    const ActionPublishFn& publish
) {
    SearchProfile prof{};
    prof.horizon = 12;
    prof.threat_max_depth = 3;
    prof.max_single_threats = 48;
    prof.max_paired_threats = 12;
    prof.use_tunnels = true;
    prof.use_volley = true;
    prof.use_combined_envelope = true;
    prof.use_paired_chains = true;
    prof.collision_rivals = 2;
    prof.collision_depth = 7;
    prof.collision_budget_ms = 6;
    prof.threat_budget_no_bomb_ms = 12;
    prof.threat_budget_bomb_ms = 22;
    prof.use_endgame_solver = true;
    prof.endgame_max_cells = 64;
    prof.endgame_max_depth = 9;
    prof.endgame_budget_ms = 35;
    prof.attack_scale = 1.0;
    prof.noise_scale = 0.055;
    prof.softmax_temp = 0.0;
    return run_configurable_search(topo, state, agent_id, mem, stop_flag, publish, prof);
}

std::unique_ptr<ISearchStrategy> StrategyFactory::create(DifficultyLevel level) {
    switch (level) {
        case DifficultyLevel::Easy:
            return std::make_unique<NoviceStrategy>();
        case DifficultyLevel::Normal:
            return std::make_unique<TacticalStrategy>();
        case DifficultyLevel::Hard:
            return std::make_unique<AdvancedSearchStrategy>();
        case DifficultyLevel::Master:
            return std::make_unique<MasterSearchStrategy>();
    }
    return std::make_unique<TacticalStrategy>();
}

}  // namespace beatbot

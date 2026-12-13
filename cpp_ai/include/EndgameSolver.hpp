#pragma once

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <functional>
#include <vector>

#include "FastSimulator.hpp"
#include "MovementGame.hpp"

namespace beatbot {

struct EndgameTTEntry {
    uint64_t key = 0;
    int16_t value = 0;
    uint8_t depth = 0;
    uint8_t flag = 0;
    uint32_t stamp = 0;
};

struct EndgameTT {
    static constexpr size_t SIZE = 1U << 17;  // 131,072 entries (~2 MB per Master agent)
    static constexpr size_t MASK = SIZE - 1;
    std::vector<EndgameTTEntry> table;
    uint32_t stamp = 0;

    void prepare() {
        if (table.size() != SIZE) {
            table.assign(SIZE, EndgameTTEntry{});
            stamp = 0;
        }
        if (++stamp == 0) {
            for (auto& e : table) e.stamp = 0;
            stamp = 1;
        }
    }
};

/**
 * Thread-safe 2-player exact bitboard Alpha-Beta + Fictitious Play endgame solver.
 * Improvements over reference bots:
 *  - Zero global state (uses per-agent EndgameTT and RNG).
 *  - Supports up to 64 active non-wall cells (vs 32 in Astra / 48 in Mohen).
 *  - Fixes Phase 2 fair same-cell simultaneous bomb conflict.
 *  - Cooperative stop_flag + anytime callback after each iterative deepening ply.
 */
class EndgameSolver {
public:
    using Bits = uint64_t;
    using ProgressCallback = std::function<void(int dir, int bomb)>;

    struct State {
        Bits crates = 0;
        Bits bomb[2][5]{};
        Bits fire[2]{};
        uint8_t pos[2]{};
        uint8_t k = 0;
        int16_t result = 2001;
    };

    const TurnContext& ctx;
    int enemy = 0;
    int K = 0;
    int capacity = 2;
    int range = 3;
    std::array<int, 64> cells{};
    std::array<int, CMAX> index{};
    std::array<std::array<int, 5>, 64> next{};
    std::array<std::array<std::array<int, MAX_RANGE>, 4>, 64> ray{};

    std::array<Bits, 64> bits{};
    std::array<Bits, 32> available{};
    std::array<Bits, 64> adj{};
    std::array<Bits, 64> z_crate{};
    std::array<std::array<Bits, 64>, 2> z_pos{};
    std::array<std::array<Bits, 64>, 2> z_fire{};
    std::array<std::array<std::array<Bits, 64>, 5>, 2> z_bomb{};
    std::array<Bits, 32> z_time{};

    double kill_diff = 0.0;
    State initial{};
    EndgameTT& tt;
    const std::atomic<bool>& stop_flag;
    std::chrono::steady_clock::time_point deadline;
    uint64_t& rng_state;
    bool aborted = false;
    int nodes = 0;

    EndgameSolver(
        const TurnContext& context,
        int rival_id,
        EndgameTT& trans_table,
        const std::atomic<bool>& stop,
        std::chrono::steady_clock::time_point end_time,
        uint64_t& rng
    )
        : ctx(context),
          enemy(rival_id),
          capacity(context.topo->bomb_capacity),
          range(context.topo->bomb_range),
          kill_diff(context.player_kills[context.me] - context.player_kills[rival_id]),
          tt(trans_table),
          stop_flag(stop),
          deadline(end_time),
          rng_state(rng) {
        const ArenaTopology& topo = *ctx.topo;
        std::fill_n(index.begin(), topo.cells, -1);

        for (int c = 0; c < topo.cells; ++c) {
            if (ctx.tile[c] != 2 && K < 64) {
                index[c] = K;
                cells[K] = c;
                bits[K] = Bits(1) << K;
                ++K;
            }
        }

        for (int i = 0; i < K; ++i) {
            const int c = cells[i];
            if (ctx.tile[c] == 1) initial.crates |= bits[i];
            adj[i] = 0;
            for (int d = 0; d < 5; ++d) {
                const int z = topo.neighbor[c][d];
                next[i][d] = (z >= 0) ? index[z] : -1;
                if (d < 4 && next[i][d] >= 0) adj[i] |= bits[next[i][d]];
            }
            for (int d = 0; d < 4; ++d) {
                for (int r = 0; r < MAX_RANGE; ++r) {
                    const int z = topo.ray[c][d][r];
                    ray[i][d][r] = (z >= 0) ? index[z] : -1;
                }
            }
        }

        for (int k = 0; k < 32; ++k) {
            Bits mask = 0;
            for (int i = 0; i < K; ++i) {
                if (topo.collapse_turn[cells[i]] > ctx.turn + k) {
                    mask |= bits[i];
                }
            }
            available[k] = mask;
        }

        const int my_idx = index[ctx.player_cell[ctx.me]];
        const int en_idx = index[ctx.player_cell[enemy]];
        initial.pos[0] = static_cast<uint8_t>(std::max(0, my_idx));
        initial.pos[1] = static_cast<uint8_t>(std::max(0, en_idx));

        for (int i = 0; i < ctx.bombs.count; ++i) {
            const SimBomb& b = ctx.bombs.data[i];
            const int idx = index[b.cell];
            if (idx < 0) continue;
            const int owner = (b.owner == ctx.me) ? 0 : 1;
            const int rem = std::clamp(b.explode_at - ctx.turn, 0, 4);
            initial.bomb[owner][rem] |= bits[idx];
        }

        for (int i = 0; i < K; ++i) {
            const int c = cells[i];
            if (ctx.has_source_owners) {
                if (ctx.source_expiry[ctx.me][c] >= ctx.turn) initial.fire[0] |= bits[i];
                if (ctx.source_expiry[enemy][c] >= ctx.turn) initial.fire[1] |= bits[i];
            } else if (ctx.flame_expiry[c] >= ctx.turn) {
                // Fallback when flame owners were omitted: mark fire on both so fatality still applies
                initial.fire[0] |= bits[i];
                initial.fire[1] |= bits[i];
            }
        }

        // Deterministic splitmix64 Zobrist keys independent of move ordering RNG
        Bits seed = 0x1e390dc89f3795bdULL;
        auto next_key = [&]() -> Bits {
            seed += 0x9e3779b97f4a7c15ULL;
            Bits z = seed;
            z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
            z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
            return z ^ (z >> 31);
        };
        for (int i = 0; i < K; ++i) {
            z_crate[i] = next_key();
            for (int p = 0; p < 2; ++p) {
                z_pos[p][i] = next_key();
                z_fire[p][i] = next_key();
                for (int t = 0; t < 5; ++t) z_bomb[p][t][i] = next_key();
            }
        }
        for (auto& v : z_time) v = next_key();

        tt.prepare();
    }

    inline Bits all_bombs(const State& s) const noexcept {
        Bits b = 0;
        for (int p = 0; p < 2; ++p) {
            for (int t = 0; t < 5; ++t) b |= s.bomb[p][t];
        }
        return b;
    }

    inline Bits neighbors(Bits mask) const noexcept {
        Bits out = 0;
        while (mask) {
            const int c = ctz64(mask);
            mask &= mask - 1;
            out |= adj[c];
        }
        return out;
    }

    inline int outcome(bool a, bool b, Bits fire0, Bits fire1, int ca, int cb) const noexcept {
        const double diff = kill_diff
            + ((!b && (fire0 & bits[cb]) != 0) ? 1.0 : 0.0)
            - ((!a && (fire1 & bits[ca]) != 0) ? 1.0 : 0.0);
        const double score = (a ? 1.0 : 0.0) - (b ? 1.0 : 0.0) + 0.5 * diff;
        if (score > 1e-8) return 1000;
        if (score < -1e-8) return -1000;
        return 0;
    }

    State step(const State& in, int a, int b, Bits* lethal = nullptr, Bits* walkable = nullptr) const noexcept {
        State s = in;
        const int k = s.k;
        const Bits valid = available[std::min(k, 31)];

        // Phase 1: Shrink cleanup
        s.crates &= valid;
        for (int p = 0; p < 2; ++p) {
            s.fire[p] &= valid;
            for (int t = 0; t < 5; ++t) s.bomb[p][t] &= valid;
        }
        const bool live[2] = {(valid & bits[s.pos[0]]) != 0, (valid & bits[s.pos[1]]) != 0};

        // Phase 2: Fair bomb placement (same-cell conflict rejects both eligible players!)
        Bits occupied = all_bombs(s);
        const int acts[2] = {a, b};
        bool eligible[2] = {false, false};
        for (int p = 0; p < 2; ++p) {
            if (live[p] && acts[p] >= 5 && !(occupied & bits[s.pos[p]])) {
                Bits own = 0;
                for (int t = 0; t < 5; ++t) own |= s.bomb[p][t];
                if (popcount64(own) < capacity) {
                    eligible[p] = true;
                }
            }
        }
        if (eligible[0] && eligible[1] && s.pos[0] == s.pos[1]) {
            eligible[0] = false;
            eligible[1] = false;
        }
        for (int p = 0; p < 2; ++p) {
            if (eligible[p]) {
                s.bomb[p][4] |= bits[s.pos[p]];
                occupied |= bits[s.pos[p]];
            }
        }

        // Phase 3: Simultaneous movement
        const Bits floor = valid & ~s.crates;
        int dest[2];
        for (int p = 0; p < 2; ++p) {
            const int c = s.pos[p];
            const int z = next[c][acts[p] % 5];
            dest[p] = (live[p] && z >= 0 && (floor & bits[z]) && (!(occupied & bits[z]) || z == c)) ? z : c;
        }
        if (live[0] && live[1] && dest[0] == dest[1]) {
            dest[0] = s.pos[0];
            dest[1] = s.pos[1];
        }

        // Phase 4: Detonation & chain reactions
        const Bits old_fire = s.fire[0] | s.fire[1];
        Bits queued = s.bomb[0][0] | s.bomb[1][0] | (old_fire & occupied);
        Bits exploded = 0;
        Bits hit[2] = {0, 0};
        Bits owner0 = 0;
        for (int t = 0; t < 5; ++t) owner0 |= s.bomb[0][t];

        while (queued) {
            const int c = ctz64(queued);
            queued &= queued - 1;
            if (exploded & bits[c]) continue;
            exploded |= bits[c];
            const int owner = (owner0 & bits[c]) ? 0 : 1;
            hit[owner] |= bits[c];
            for (int d = 0; d < 4; ++d) {
                for (int r = 0; r < range; ++r) {
                    const int z = ray[c][d][r];
                    if (z < 0 || !(valid & bits[z])) break;
                    hit[owner] |= bits[z];
                    if (s.crates & bits[z]) break;
                    if (occupied & bits[z]) {
                        queued |= bits[z] & ~exploded;
                        break;
                    }
                }
            }
        }

        // Phase 5: Flames, crate destruction, elimination, turn advance
        const Bits danger = old_fire | hit[0] | hit[1];
        if (lethal) *lethal = danger;
        if (walkable) *walkable = floor & ~occupied;

        const bool after[2] = {live[0] && !(danger & bits[dest[0]]), live[1] && !(danger & bits[dest[1]])};
        if (!after[0] || !after[1]) {
            s.result = static_cast<int16_t>(
                outcome(after[0], after[1], s.fire[0] | hit[0], s.fire[1] | hit[1], dest[0], dest[1])
            );
        }
        s.crates &= ~(hit[0] | hit[1]);
        for (int p = 0; p < 2; ++p) {
            for (int t = 0; t < 4; ++t) {
                s.bomb[p][t] = s.bomb[p][t + 1] & ~exploded;
            }
            s.bomb[p][4] = 0;
            s.fire[p] = hit[p];
            s.pos[p] = static_cast<uint8_t>(dest[p]);
        }
        ++s.k;
        return s;
    }

    int legal_actions(const State& s, int p, int out[10]) const noexcept {
        const Bits occ = all_bombs(s);
        Bits own = 0;
        for (int t = 0; t < 5; ++t) own |= s.bomb[p][t];
        const int c = s.pos[p];
        const bool drop = (popcount64(own) < capacity) && !(occ & bits[c]);
        const Bits floor = available[std::min(31, static_cast<int>(s.k))] & ~s.crates;
        int count = 0;
        for (int d = 0; d < 5; ++d) {
            const int z = next[c][d];
            if (d < 4 && (z < 0 || !(floor & bits[z]) || (occ & bits[z]))) continue;
            out[count++] = d;
            if (drop) out[count++] = d + 5;
        }
        return count;
    }

    Bits hash_state(const State& s) const noexcept {
        Bits h = z_time[std::min(31, static_cast<int>(s.k))] ^ z_pos[0][s.pos[0]] ^ z_pos[1][s.pos[1]];
        auto xor_mask = [&](Bits mask, const std::array<Bits, 64>& keys) {
            while (mask) {
                const int c = ctz64(mask);
                mask &= mask - 1;
                h ^= keys[c];
            }
        };
        xor_mask(s.crates, z_crate);
        for (int p = 0; p < 2; ++p) {
            xor_mask(s.fire[p], z_fire[p]);
            for (int t = 0; t < 5; ++t) xor_mask(s.bomb[p][t], z_bomb[p][t]);
        }
        return h;
    }

    int evaluate(State s) const noexcept {
        Bits r[2] = {bits[s.pos[0]], bits[s.pos[1]]};
        int life[2] = {0, 0};
        double room[2] = {0.0, 0.0};
        for (int k = 0; k < 8; ++k) {
            const int now = s.k;
            Bits danger = 0, walk = 0;
            s = step(s, 4, 4, &danger, &walk);
            const Bits avail_now = available[std::min(now, 31)];
            for (int p = 0; p < 2; ++p) {
                r[p] &= avail_now;
                r[p] = (r[p] | (neighbors(r[p]) & walk)) & ~danger;
                if (r[p]) life[p] = k + 1;
                room[p] += std::log1p(static_cast<double>(popcount64(r[p])));
            }
            if (!available[std::min(31, static_cast<int>(s.k))]) {
                if (r[0] && r[1]) {
                    return kill_diff > 1e-8 ? 900 : (kill_diff < -1e-8 ? -900 : 0);
                }
                break;
            }
        }
        if (!r[0] || !r[1]) {
            if (r[0]) return 850;
            if (r[1]) return -850;
            if (life[0] != life[1]) return life[0] > life[1] ? 800 : -800;
            return kill_diff > 1e-8 ? 700 : (kill_diff < -1e-8 ? -700 : 0);
        }
        return static_cast<int>(
            4.0 * (room[0] - room[1]) + 2.0 * (popcount64(r[0]) - popcount64(r[1]))
        );
    }

    int search(const State& s, int depth, int alpha, int beta) {
        if (s.result != 2001) return s.result;
        if ((++nodes & 63) == 0) {
            if (stop_flag.load(std::memory_order_relaxed) ||
                std::chrono::steady_clock::now() >= deadline) {
                aborted = true;
                return 0;
            }
        }
        if (depth <= 0) return evaluate(s);

        const Bits key = hash_state(s);
        EndgameTTEntry& entry = tt.table[key & EndgameTT::MASK];
        int preferred = -1;
        if (entry.stamp == tt.stamp && entry.key == key) {
            preferred = entry.flag >> 2;
            if (entry.depth >= depth) {
                const int bound = entry.flag & 3;
                if (bound == 0) return entry.value;
                if (bound == 1) alpha = std::max(alpha, static_cast<int>(entry.value));
                else beta = std::min(beta, static_cast<int>(entry.value));
                if (alpha >= beta) return entry.value;
            }
        }

        const int alpha_start = alpha;
        const int beta_start = beta;
        int aa[10], bb[10];
        const int an = legal_actions(s, 0, aa);
        const int bn = legal_actions(s, 1, bb);
        for (int i = 0; i < an; ++i) {
            if (aa[i] == preferred) {
                std::swap(aa[0], aa[i]);
                break;
            }
        }

        int best = -1100;
        int best_act = aa[0];
        for (int i = 0; i < an; ++i) {
            int worst = 1100;
            for (int j = 0; j < bn; ++j) {
                const int v = search(step(s, aa[i], bb[j]), depth - 1, alpha, std::min(beta, worst));
                if (aborted) return 0;
                if (v < worst) worst = v;
                if (worst <= alpha) break;
            }
            if (worst > best) {
                best = worst;
                best_act = aa[i];
            }
            if (best > alpha) alpha = best;
            if (alpha >= beta) break;
        }

        const uint8_t bound = (best <= alpha_start) ? 2 : (best >= beta_start ? 1 : 0);
        entry = EndgameTTEntry{
            key,
            static_cast<int16_t>(best),
            static_cast<uint8_t>(depth),
            static_cast<uint8_t>(bound | (best_act << 2)),
            tt.stamp
        };
        return best;
    }

    std::pair<int, int> solve(
        int fallback_dir,
        int fallback_bomb,
        int max_depth,
        const ProgressCallback& on_progress
    ) {
        int aa[10], bb[10];
        const int an = legal_actions(initial, 0, aa);
        const int bn = legal_actions(initial, 1, bb);
        if (an == 0 || bn == 0) return {fallback_dir, fallback_bomb};

        const int preferred = fallback_dir + 5 * fallback_bomb;
        for (int i = 0; i < an; ++i) {
            if (aa[i] == preferred) {
                std::swap(aa[0], aa[i]);
                break;
            }
        }

        int chosen_dir = fallback_dir;
        int chosen_bomb = fallback_bomb;
        double final_policy[10]{};
        int policy_actions[10]{};
        int policy_count = 0;

        for (int depth = 1; depth <= max_depth; ++depth) {
            int matrix[10][10]{};
            int best = -1100;
            int choice = -1;
            double best_avg = -1e10;

            for (int i = 0; i < an && !aborted; ++i) {
                int worst = 1100;
                double avg = 0.0;
                for (int j = 0; j < bn; ++j) {
                    const int v = search(step(initial, aa[i], bb[j]), depth - 1, -1100, 1100);
                    if (aborted) break;
                    matrix[i][j] = v;
                    if (v < worst) worst = v;
                    avg += v;
                }
                if (aborted) break;
                if (worst > best || (worst == best && avg > best_avg + 0.01)) {
                    best = worst;
                    choice = aa[i];
                    best_avg = avg;
                }
            }

            if (aborted || choice < 0) break;
            chosen_dir = choice % 5;
            chosen_bomb = choice / 5;

            // Fictitious play finds a mixed maximin strategy when pure actions are exploitable
            double row_count[10]{}, row_sum[10]{}, col_sum[10]{};
            for (int iter = 0; iter < 600; ++iter) {
                int ri = 0, cj = 0;
                for (int i = 1; i < an; ++i) if (row_sum[i] > row_sum[ri]) ri = i;
                for (int j = 1; j < bn; ++j) if (col_sum[j] < col_sum[cj]) cj = j;
                row_count[ri] += 1.0;
                for (int i = 0; i < an; ++i) row_sum[i] += matrix[i][cj];
                for (int j = 0; j < bn; ++j) col_sum[j] += matrix[ri][j];
            }
            double lower = 1e9;
            for (int j = 0; j < bn; ++j) lower = std::min(lower, col_sum[j] / 600.0);
            policy_count = 0;
            if (lower > best + 8.0) {
                policy_count = an;
                for (int i = 0; i < an; ++i) {
                    policy_actions[i] = aa[i];
                    final_policy[i] = row_count[i] / 600.0;
                }
            }

            // Sample immediately if mixed, else publish deterministic best for anytime safety
            int pub_dir = chosen_dir;
            int pub_bomb = chosen_bomb;
            if (policy_count > 0) {
                rng_state ^= rng_state << 13;
                rng_state ^= rng_state >> 7;
                rng_state ^= rng_state << 17;
                double draw = static_cast<double>(rng_state & 65535U) / 65535.0;
                for (int i = 0; i < policy_count; ++i) {
                    draw -= final_policy[i];
                    if (draw <= 0.0) {
                        pub_dir = policy_actions[i] % 5;
                        pub_bomb = policy_actions[i] / 5;
                        break;
                    }
                }
                chosen_dir = pub_dir;
                chosen_bomb = pub_bomb;
            }
            if (on_progress) on_progress(pub_dir, pub_bomb);

            for (int i = 0; i < an; ++i) {
                if (aa[i] == choice) {
                    std::swap(aa[0], aa[i]);
                    break;
                }
            }
            if (best >= 1000 || stop_flag.load(std::memory_order_relaxed) ||
                std::chrono::steady_clock::now() >= deadline) {
                break;
            }
        }

        return {chosen_dir, chosen_bomb};
    }
};

}  // namespace beatbot

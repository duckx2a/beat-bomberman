#pragma once

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <vector>

#include "FastSimulator.hpp"

namespace beatbot {

inline int popcount32(uint32_t v) noexcept {
#if defined(_MSC_VER)
    return static_cast<int>(__popcnt(v));
#else
    return __builtin_popcount(v);
#endif
}

inline int popcount64(uint64_t v) noexcept {
#if defined(_MSC_VER)
    return static_cast<int>(__popcnt64(v));
#else
    return __builtin_popcountll(v);
#endif
}

inline int ctz64(uint64_t v) noexcept {
#if defined(_MSC_VER)
    unsigned long idx = 0;
    _BitScanForward64(&idx, v);
    return static_cast<int>(idx);
#else
    return __builtin_ctzll(v);
#endif
}

/**
 * Simultaneous 2-player movement collision minimax over a fixed Forecast bomb schedule.
 * Models target conflicts (both stay), blocking stationary players, legal swaps,
 * KillShare-aware terminal evaluation, and >2p rational enemy survival filtering.
 * Uses a caller-owned scratch memo vector and cooperative cancellation (no exceptions).
 */
class MovementGame {
public:
    static constexpr int16_t UNSET = 32767;
    static constexpr int ABORTED_SENTINEL = -30000;

    const Forecast& f;
    const TurnContext& ctx;
    int enemy = 0;
    int h = 0;
    int K = 0;
    std::array<int, CMAX> cell_map{};
    std::vector<int16_t>& memo;
    const std::atomic<bool>& stop_flag;
    std::chrono::steady_clock::time_point deadline;
    int nodes = 0;
    bool aborted = false;

    MovementGame(
        const Forecast& forecast,
        const TurnContext& context,
        int rival_id,
        int max_depth,
        std::vector<int16_t>& scratch_memo,
        const std::atomic<bool>& stop,
        std::chrono::steady_clock::time_point end_time
    )
        : f(forecast),
          ctx(context),
          enemy(rival_id),
          h(std::min(max_depth, forecast.horizon)),
          memo(scratch_memo),
          stop_flag(stop),
          deadline(end_time) {
        const ArenaTopology& topo = *ctx.topo;
        std::fill_n(cell_map.begin(), topo.cells, -1);
        const int a = ctx.player_cell[ctx.me];
        const int b = ctx.player_cell[enemy];
        for (int c = 0; c < topo.cells; ++c) {
            if (ctx.tile[c] == 2) continue;
            const int da = topo.manhattan(c, a);
            const int db = topo.manhattan(c, b);
            if (std::min(da, db) <= h) {
                cell_map[c] = K++;
            }
        }
        const size_t need = static_cast<size_t>(h) * static_cast<size_t>(K) * static_cast<size_t>(K);
        memo.assign(need, UNSET);
    }

    inline bool enemy_can_live(int k, int a, int b, int na, int nb) const noexcept {
        if (!f.open[k][b]) return false;
        if (f.open[k][a] && na == nb) nb = b;
        return f.safe[k][nb] && f.viable[k + 1][nb];
    }

    inline int evaluate_terminal(int k, int a, int b, bool la, bool lb) const noexcept {
        if (la && lb) return 2001;
        if (ctx.alive_count > 2) {
            if (!la) return lb ? -1000 : -750;
            return (k + 1 >= f.horizon || f.viable[k + 1][a]) ? 700 : -500;
        }
        double diff = ctx.player_kills[ctx.me] - ctx.player_kills[enemy];
        if (!la && f.open[k][a]) {
            const uint32_t owners = static_cast<uint32_t>(f.owners[k][a]) & ~(1U << ctx.me);
            if (owners & (1U << enemy)) {
                diff -= 1.0 / popcount32(owners);
            }
        }
        if (!lb && f.open[k][b]) {
            const uint32_t owners = static_cast<uint32_t>(f.owners[k][b]) & ~(1U << enemy);
            if (owners & (1U << ctx.me)) {
                diff += 1.0 / popcount32(owners);
            }
        }
        const double score = (la ? 1.0 : 0.0) - (lb ? 1.0 : 0.0) + 0.5 * diff;
        if (score > 1e-7) return 1000;
        if (score < -1e-7) return -1000;
        return 0;
    }

    int transition(int k, int a, int b, int na, int nb) {
        const bool active_a = f.open[k][a] != 0;
        const bool active_b = f.open[k][b] != 0;
        if (!active_a) na = a;
        if (!active_b) nb = b;
        if (active_a && active_b && na == nb) {
            na = a;
            nb = b;
        }
        const bool la = active_a && (f.safe[k][na] != 0);
        const bool lb = active_b && (f.safe[k][nb] != 0);
        const int term = evaluate_terminal(k, na, nb, la, lb);
        if (term != 2001) return term;
        return solve(k + 1, na, nb);
    }

    int solve(int k, int a, int b) {
        if (k >= h) return 0;
        if (aborted) return 0;
        if ((++nodes & 127) == 0) {
            if (stop_flag.load(std::memory_order_relaxed) ||
                std::chrono::steady_clock::now() >= deadline) {
                aborted = true;
                return 0;
            }
        }
        const int ma = cell_map[a];
        const int mb = cell_map[b];
        if (ma < 0 || mb < 0) return 0;
        const size_t idx = (static_cast<size_t>(k) * K + ma) * K + mb;
        const int16_t cached = memo[idx];
        if (cached != UNSET) return cached;

        int aa[5], bb[5], an = 0, bn = 0;
        for (int d = 0; d < 5; ++d) {
            const int za = f.dest(k, a, d);
            if (std::find(aa, aa + an, za) == aa + an) aa[an++] = za;
            const int zb = f.dest(k, b, d);
            if (std::find(bb, bb + bn, zb) == bb + bn) bb[bn++] = zb;
        }

        int best = -1001;
        for (int i = 0; i < an; ++i) {
            int worst = 1001;
            bool rational = false;
            if (ctx.alive_count > 2) {
                for (int j = 0; j < bn; ++j) {
                    if (enemy_can_live(k, a, b, aa[i], bb[j])) {
                        rational = true;
                        break;
                    }
                }
            }
            for (int j = 0; j < bn; ++j) {
                if (rational && !enemy_can_live(k, a, b, aa[i], bb[j])) continue;
                const int val = transition(k, a, b, aa[i], bb[j]);
                if (aborted) return 0;
                if (val < worst) worst = val;
                if (worst <= best) break;
            }
            if (worst > best) best = worst;
            if (best >= 1000) break;
        }
        memo[idx] = static_cast<int16_t>(best);
        return best;
    }
};

}  // namespace beatbot

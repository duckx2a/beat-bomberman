#pragma once

#include <array>
#include <atomic>
#include <cstdint>
#include <functional>
#include <memory>
#include <string>
#include <vector>

#include "ArenaTopology.hpp"
#include "DynamicState.hpp"
#include "EndgameSolver.hpp"
#include "FastSimulator.hpp"

namespace beatbot {

enum class DifficultyLevel {
    Easy = 0,
    Normal = 1,
    Hard = 2,
    Master = 3,
};

DifficultyLevel parse_difficulty(const std::string& name);
std::string difficulty_to_string(DifficultyLevel level);

/**
 * Per-agent persistent match state and reusable scratch memory (zero shared mutable globals).
 */
struct AgentMemory {
    std::array<double, CMAX> visits{};
    std::array<int, MAX_PLAYERS> prev_cell{};
    std::array<int, MAX_PLAYERS> last_move{};
    int last_origin = -1;
    int last_requested = 4;
    int blocked_cell = -1;
    int block_streak = 0;
    int last_bomb_turn = -100;
    uint64_t rng = 0x123456789abcdefULL;

    // Pre-allocated scratch buffers reused across turns
    std::vector<int16_t> movement_memo;
    EndgameTT endgame_tt;

    void reset(int agent_id, uint64_t seed_override = 0) {
        visits.fill(0.0);
        prev_cell.fill(-1);
        last_move.fill(4);
        last_origin = -1;
        last_requested = 4;
        blocked_cell = -1;
        block_streak = 0;
        last_bomb_turn = -100;
        const uint64_t base = seed_override ? seed_override : 0x8a5cd789635d2dffULL;
        rng = base ^ (static_cast<uint64_t>(agent_id + 1) * 0x9e3779b97f4a7c15ULL);
        if (rng == 0) rng = 1;
    }

    inline double next_unit() noexcept {
        rng ^= rng << 13;
        rng ^= rng >> 7;
        rng ^= rng << 17;
        return static_cast<double>(rng >> 11) * 0x1.0p-53;
    }
};

using ActionPublishFn = std::function<void(ActionResult)>;

/**
 * Strategy Pattern interface for Bomberman AI decision making.
 * Implementations periodically publish improved best actions via `publish` and
 * cooperatively yield when `stop_flag` is raised.
 */
class ISearchStrategy {
public:
    virtual ~ISearchStrategy() = default;
    virtual DifficultyLevel difficulty() const noexcept = 0;
    virtual const char* name() const noexcept = 0;

    virtual ActionResult search(
        const ArenaTopology& topo,
        const DynamicState& state,
        int agent_id,
        AgentMemory& mem,
        const std::atomic<bool>& stop_flag,
        const ActionPublishFn& publish
    ) = 0;
};

/**
 * Easy: Casual human-friendly opponent.
 * Short horizon (5), simulated reaction lag to brand-new distant enemy bombs,
 * crate-focused wandering, no enemy threat prediction, softmax move sampling.
 */
class NoviceStrategy final : public ISearchStrategy {
public:
    DifficultyLevel difficulty() const noexcept override { return DifficultyLevel::Easy; }
    const char* name() const noexcept override { return "NoviceStrategy"; }
    ActionResult search(
        const ArenaTopology& topo,
        const DynamicState& state,
        int agent_id,
        AgentMemory& mem,
        const std::atomic<bool>& stop_flag,
        const ActionPublishFn& publish
    ) override;
};

/**
 * Normal: Balanced default opponent for 70-100 BPM human play.
 * Medium horizon (8), exact chain-reaction survival, weighted center navigation,
 * single nearest immediate enemy bomb awareness (delay=0), mild organic noise.
 */
class TacticalStrategy final : public ISearchStrategy {
public:
    DifficultyLevel difficulty() const noexcept override { return DifficultyLevel::Normal; }
    const char* name() const noexcept override { return "TacticalStrategy"; }
    ActionResult search(
        const ArenaTopology& topo,
        const DynamicState& state,
        int agent_id,
        AgentMemory& mem,
        const std::atomic<bool>& stop_flag,
        const ActionPublishFn& publish
    ) override;
};

/**
 * Hard: Strong tactical rival (optimized Astra tier without 2-bomb chains / endgame solver).
 * Full horizon (12), escape bottleneck width, tunnel risk, multi-turn threat enumeration
 * (delay=0..2) + simultaneous volley + multi-enemy envelope, lightweight collision minimax.
 */
class AdvancedSearchStrategy final : public ISearchStrategy {
public:
    DifficultyLevel difficulty() const noexcept override { return DifficultyLevel::Hard; }
    const char* name() const noexcept override { return "AdvancedSearchStrategy"; }
    ActionResult search(
        const ArenaTopology& topo,
        const DynamicState& state,
        int agent_id,
        AgentMemory& mem,
        const std::atomic<bool>& stop_flag,
        const ActionPublishFn& publish
    ) override;
};

/**
 * Master: Arena champion strength (optimized Astra + Mohen++).
 * Full horizon (12), 2-bomb chain-extension threats, full MovementGame simultaneous
 * minimax (2 rivals, KillShare aware), 64-cell Bitboard Alpha-Beta + Fictitious Play.
 */
class MasterSearchStrategy final : public ISearchStrategy {
public:
    DifficultyLevel difficulty() const noexcept override { return DifficultyLevel::Master; }
    const char* name() const noexcept override { return "MasterSearchStrategy"; }
    ActionResult search(
        const ArenaTopology& topo,
        const DynamicState& state,
        int agent_id,
        AgentMemory& mem,
        const std::atomic<bool>& stop_flag,
        const ActionPublishFn& publish
    ) override;
};

class StrategyFactory {
public:
    static std::unique_ptr<ISearchStrategy> create(DifficultyLevel level);
};

}  // namespace beatbot

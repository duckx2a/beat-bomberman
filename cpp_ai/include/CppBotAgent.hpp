#pragma once

#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <utility>

#include "ArenaTopology.hpp"
#include "DynamicState.hpp"
#include "ISearchStrategy.hpp"

namespace beatbot {

/**
 * Stateful FFI Bot Agent with persistent worker thread, RAII lifecycle,
 * Flyweight shared ArenaTopology, Strategy Pattern pluggable difficulty,
 * and atomic cooperative cancellation for low-latency BeatClock cutoffs.
 */
class CppBotAgent {
public:
    CppBotAgent(
        int agent_id,
        std::shared_ptr<const ArenaTopology> topology,
        DifficultyLevel difficulty = DifficultyLevel::Normal,
        uint64_t seed = 0
    );

    ~CppBotAgent();

    CppBotAgent(const CppBotAgent&) = delete;
    CppBotAgent& operator=(const CppBotAgent&) = delete;

    // Non-blocking: enqueues a new turn snapshot on the dedicated worker thread.
    void start_async_search(DynamicState snapshot);

    // Signals cooperative cancellation and waits for the worker to publish its best action.
    std::pair<char, int> stop_and_get_best_action();

    // Synchronous convenience method (primarily for deterministic benchmarks & tests).
    std::pair<char, int> compute_action_sync(const DynamicState& snapshot, int budget_ms = 0);

    // Dynamically swap strategy (only safe while idle / between turns).
    void set_difficulty(DifficultyLevel difficulty);

    int agent_id() const noexcept { return agent_id_; }
    DifficultyLevel difficulty() const noexcept { return difficulty_; }
    std::string strategy_name() const;

private:
    void worker_loop();
    void publish_action(ActionResult action) noexcept;
    ActionResult load_best_action() const noexcept;

    int agent_id_ = 0;
    std::shared_ptr<const ArenaTopology> topology_;
    DifficultyLevel difficulty_ = DifficultyLevel::Normal;
    std::unique_ptr<ISearchStrategy> strategy_;
    AgentMemory memory_;

    std::atomic<bool> stop_flag_{false};
    // Lock-free packed action: low byte = move char, bit 8 = bomb flag
    std::atomic<uint16_t> best_action_packed_{static_cast<uint16_t>('S')};

    std::mutex mtx_;
    std::condition_variable cv_work_;
    std::condition_variable cv_done_;
    bool shutdown_ = false;
    bool has_work_ = false;
    bool searching_ = false;
    DynamicState pending_snapshot_;
    std::thread worker_;
};

}  // namespace beatbot

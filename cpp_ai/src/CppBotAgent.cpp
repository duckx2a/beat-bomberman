#include "CppBotAgent.hpp"

#include <chrono>
#include <stdexcept>

namespace beatbot {

CppBotAgent::CppBotAgent(
    int agent_id,
    std::shared_ptr<const ArenaTopology> topology,
    DifficultyLevel difficulty,
    uint64_t seed
)
    : agent_id_(agent_id),
      topology_(std::move(topology)),
      difficulty_(difficulty),
      strategy_(StrategyFactory::create(difficulty)) {
    if (!topology_) {
        throw std::invalid_argument("ArenaTopology cannot be null");
    }
    if (agent_id_ < 0 || agent_id_ >= topology_->player_count) {
        throw std::invalid_argument("agent_id out of range");
    }
    memory_.reset(agent_id_, seed);
    worker_ = std::thread(&CppBotAgent::worker_loop, this);
}

CppBotAgent::~CppBotAgent() {
    stop_flag_.store(true, std::memory_order_release);
    {
        std::lock_guard<std::mutex> lock(mtx_);
        shutdown_ = true;
    }
    cv_work_.notify_one();
    if (worker_.joinable()) {
        worker_.join();
    }
}

void CppBotAgent::publish_action(ActionResult action) noexcept {
    const uint16_t packed = static_cast<uint16_t>(static_cast<uint8_t>(action.move)) |
        (static_cast<uint16_t>(action.bomb ? 1 : 0) << 8);
    best_action_packed_.store(packed, std::memory_order_release);
}

ActionResult CppBotAgent::load_best_action() const noexcept {
    const uint16_t packed = best_action_packed_.load(std::memory_order_acquire);
    return ActionResult{
        static_cast<char>(packed & 0xFFU),
        static_cast<int>((packed >> 8) & 1U)
    };
}

void CppBotAgent::start_async_search(DynamicState snapshot) {
    // Ensure any previous search has cleanly stopped before mutating pending_snapshot_
    {
        std::unique_lock<std::mutex> lock(mtx_);
        if (searching_ || has_work_) {
            stop_flag_.store(true, std::memory_order_release);
            cv_done_.wait(lock, [this]() { return !searching_ && !has_work_; });
        }
        stop_flag_.store(false, std::memory_order_release);
        publish_action(ActionResult{'S', 0});
        pending_snapshot_ = std::move(snapshot);
        has_work_ = true;
    }
    cv_work_.notify_one();
}

std::pair<char, int> CppBotAgent::stop_and_get_best_action() {
    stop_flag_.store(true, std::memory_order_release);
    {
        std::unique_lock<std::mutex> lock(mtx_);
        cv_done_.wait(lock, [this]() { return !searching_ && !has_work_; });
    }
    return load_best_action().to_pair();
}

std::pair<char, int> CppBotAgent::compute_action_sync(const DynamicState& snapshot, int budget_ms) {
    if (budget_ms <= 0) {
        std::unique_lock<std::mutex> lock(mtx_);
        if (searching_ || has_work_) {
            stop_flag_.store(true, std::memory_order_release);
            cv_done_.wait(lock, [this]() { return !searching_ && !has_work_; });
        }
        stop_flag_.store(false, std::memory_order_release);
        publish_action(ActionResult{'S', 0});
        const ActionResult res = strategy_->search(
            *topology_,
            snapshot,
            agent_id_,
            memory_,
            stop_flag_,
            [this](ActionResult a) { publish_action(a); }
        );
        return res.to_pair();
    }

    start_async_search(snapshot);
    std::this_thread::sleep_for(std::chrono::milliseconds(budget_ms));
    return stop_and_get_best_action();
}

void CppBotAgent::set_difficulty(DifficultyLevel difficulty) {
    std::unique_lock<std::mutex> lock(mtx_);
    if (searching_ || has_work_) {
        stop_flag_.store(true, std::memory_order_release);
        cv_done_.wait(lock, [this]() { return !searching_ && !has_work_; });
    }
    difficulty_ = difficulty;
    strategy_ = StrategyFactory::create(difficulty);
}

std::string CppBotAgent::strategy_name() const {
    return strategy_ ? std::string(strategy_->name()) : std::string("None");
}

void CppBotAgent::worker_loop() {
    while (true) {
        DynamicState snap;
        {
            std::unique_lock<std::mutex> lock(mtx_);
            cv_work_.wait(lock, [this]() { return shutdown_ || has_work_; });
            if (shutdown_) break;
            snap = std::move(pending_snapshot_);
            has_work_ = false;
            searching_ = true;
        }

        const ActionResult result = strategy_->search(
            *topology_,
            snap,
            agent_id_,
            memory_,
            stop_flag_,
            [this](ActionResult a) { publish_action(a); }
        );
        publish_action(result);

        {
            std::lock_guard<std::mutex> lock(mtx_);
            searching_ = false;
        }
        cv_done_.notify_all();
    }
}

}  // namespace beatbot
